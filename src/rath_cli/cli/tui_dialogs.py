"""OpenCode-style modal picker dialogs for switching models/providers and resuming sessions."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prompt_toolkit.buffer import Buffer
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.layout import (
    BufferControl,
    Dimension,
    FormattedTextControl,
    HSplit,
    VSplit,
    Window,
)
from prompt_toolkit.layout.containers import AnyContainer
from prompt_toolkit.layout.controls import UIContent, UIControl
from prompt_toolkit.layout.processors import PasswordProcessor, Processor
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.widgets import Frame

from rath_cli.auth import (
    KEYLESS_PROVIDERS,
    PROVIDER_API_KEY_ENV,
    AuthStore,
    mask_secret,
    resolve_api_key,
)
from rath_cli.cli.theme import sanitize_terminal_text
from rath_cli.config import McpServerConfig
from rath_cli.mcp import McpServerInfo
from rath_cli.session import MessageEntry, SessionError, SessionStore
from rath_cli.skills import SkillMetadata, SkillRegistry

# Curated defaults per provider so the model picker is immediately useful even offline.
PROVIDER_MODEL_PRESETS: dict[str, tuple[str, ...]] = {
    "openrouter": (
        "anthropic/claude-sonnet-4",
        "anthropic/claude-opus-4",
        "openai/gpt-4o",
        "openai/gpt-4o-mini",
        "google/gemini-2.5-pro",
        "deepseek/deepseek-r1",
    ),
    "anthropic": (
        "claude-sonnet-4-20250514",
        "claude-opus-4-20250514",
        "claude-3-7-sonnet-20250219",
        "claude-3-5-haiku-20241022",
    ),
    "openai": (
        "gpt-4o",
        "gpt-4o-mini",
        "o3-mini",
        "o1",
    ),
    "opencode_zen": (
        "claude-sonnet-4",
        "gpt-4o",
        "big-pickle",
    ),
    "opencode_zen_free": (
        "big-pickle",
        "kimi-k2.5-free",
        "glm-4.7-free",
        "minimax-m2.1-free",
    ),
    "llama_cpp": ("local-model",),
}

PROVIDER_ENV_HINT: dict[str, str] = {
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "opencode_zen": "OPENCODE_ZEN_API_KEY",
    "opencode_zen_free": "keyless",
    "llama_cpp": "local",
}

NEW_SESSION_SENTINEL = "__new_session__"
MCP_ADD_SENTINEL = "__mcp_add__"
MCP_RECONNECT_ALL_SENTINEL = "__mcp_reconnect_all__"
SKILL_CREATE_SENTINEL = "__skill_create__"
SKILL_IMPORT_SENTINEL = "__skill_import__"
SKILL_RELOAD_SENTINEL = "__skill_reload__"
SKILL_CLEAR_SENTINEL = "__skill_clear__"


@dataclass(frozen=True, slots=True)
class PickerOption:
    """One selectable (or disabled) item in a modal picker list."""

    value: Any
    label: str
    group: str = ""
    meta: str = ""
    active: bool = False
    disabled: bool = False
    search_text: str = ""

    def matches(self, query: str) -> bool:
        tokens = query.lower().split()
        if not tokens:
            return True
        haystack = f"{self.group} {self.label} {self.meta} {self.search_text}".lower()
        return all(token in haystack for token in tokens)


@dataclass(frozen=True, slots=True)
class _DisplayRow:
    kind: str  # "header" | "option" | "empty"
    text: str = ""
    option: PickerOption | None = None


class _PickerListControl(UIControl):
    """Scrollable, clickable list view for a PickerDialog."""

    def __init__(self, dialog: PickerDialog) -> None:
        self._dialog = dialog

    def create_content(self, width: int, height: int) -> UIContent:
        rows = self._dialog.visible_rows
        selected_row = self._dialog.selected_row_index
        inner_width = max(20, width)

        def render_line(idx: int) -> StyleAndTextTuples:
            if not 0 <= idx < len(rows):
                return []
            row = rows[idx]
            if row.kind == "header":
                return [("class:dialog.group", f" {row.text}")]
            elif row.kind == "empty":
                return [("class:dialog.muted", f" {row.text}")]
            elif row.option is not None:
                opt = row.option
                is_sel = idx == selected_row
                marker = "●" if opt.active else " "
                if opt.disabled:
                    style = "class:dialog.disabled"
                    meta_style = "class:dialog.disabled"
                elif is_sel:
                    style = "class:dialog.item.selected"
                    meta_style = "class:dialog.meta.selected"
                else:
                    style = "class:dialog.item"
                    meta_style = "class:dialog.meta"

                prefix = f" {marker} "
                label = sanitize_terminal_text(opt.label)
                meta = sanitize_terminal_text(opt.meta)
                if meta:
                    max_label = max(12, inner_width - len(prefix) - len(meta) - 3)
                    if len(label) > max_label:
                        label = label[: max_label - 1] + "…"
                    gap = max(2, inner_width - len(prefix) - len(label) - len(meta) - 1)
                    return [
                        (style, f"{prefix}{label}{' ' * gap}"),
                        (meta_style, f"{meta} "),
                    ]
                else:
                    pad = max(1, inner_width - len(prefix) - len(label))
                    return [(style, f"{prefix}{label}{' ' * pad}")]
            return []

        cursor_y = max(0, min(selected_row, len(rows) - 1))
        return UIContent(
            get_line=render_line,
            line_count=max(1, len(rows)),
            cursor_position=Point(x=0, y=cursor_y),
            show_cursor=False,
        )

    def mouse_handler(self, mouse_event: MouseEvent):  # type: ignore[override]
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self._dialog.move(-1)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self._dialog.move(1)
            return None
        if (
            mouse_event.event_type == MouseEventType.MOUSE_UP
            and mouse_event.button == MouseButton.LEFT
            and self._dialog.select_row(mouse_event.position.y)
        ):
            self._dialog.confirm()
            return None
        return NotImplemented


class PickerDialog:
    """Reusable centered modal dialog with search filter, keyboard nav, and mouse click."""

    def __init__(
        self,
        *,
        title: str,
        options: Sequence[PickerOption],
        on_select: Callable[[Any], None],
        on_cancel: Callable[[], None],
        on_invalidate: Callable[[], None],
        footer_hint: str = "↑/↓ move · Enter select · Esc close",
        custom_option_builder: Callable[[str], PickerOption | None] | None = None,
        max_visible_rows: int = 14,
        initial_value: Any = None,
        status: str | None = None,
    ) -> None:
        self.title = title
        self.footer_hint = footer_hint
        self.status = status
        self._all_options: list[PickerOption] = list(options)
        self._on_select = on_select
        self._on_cancel = on_cancel
        self._on_invalidate = on_invalidate
        self._custom_option_builder = custom_option_builder
        self._max_visible_rows = max(4, max_visible_rows)
        self._initial_value = initial_value

        self.filter_buffer = Buffer(multiline=False)
        self.filter_buffer.on_text_changed += self._on_filter_changed

        self.visible_rows: list[_DisplayRow] = []
        self.selected_row_index: int = -1
        self._rebuild_rows(prefer_active=True)

        self._list_control = _PickerListControl(self)
        self.filter_window = Window(
            content=BufferControl(buffer=self.filter_buffer),
            height=1,
            style="class:dialog.input",
        )
        self.list_window = Window(
            content=self._list_control,
            height=Dimension(min=4, max=self._max_visible_rows),
            style="class:dialog.body",
        )
        self.container: AnyContainer = self._build_container()

    def _build_container(self) -> AnyContainer:
        search_bar = VSplit(
            [
                Window(
                    content=FormattedTextControl([("class:dialog.prompt", " / ")]),
                    dont_extend_width=True,
                    height=1,
                    style="class:dialog.input",
                ),
                self.filter_window,
            ],
            height=1,
            style="class:dialog.input",
        )
        divider = Window(height=1, char="─", style="class:dialog.border")
        footer = Window(
            content=FormattedTextControl(
                [("class:dialog.muted", f" {self.footer_hint}")]
            ),
            height=1,
            style="class:dialog.body",
        )
        body = HSplit(
            [
                search_bar,
                divider,
                self.list_window,
                divider,
                *(
                    [
                        Window(
                            content=FormattedTextControl(
                                lambda: [
                                    (
                                        "class:dialog.muted",
                                        f" {sanitize_terminal_text(self.status or '')}",
                                    )
                                ]
                            ),
                            height=Dimension(min=1, max=3),
                            wrap_lines=True,
                            style="class:dialog.body",
                        )
                    ]
                    if self.status is not None
                    else []
                ),
                footer,
            ],
            width=Dimension(min=56, preferred=74, max=96),
            style="class:dialog.body",
        )
        return Frame(body=body, title=f" {self.title} ", style="class:dialog")

    def _on_filter_changed(self, _buf: Buffer) -> None:
        self._rebuild_rows(prefer_active=False)
        self._on_invalidate()

    def replace_options(self, options: Sequence[PickerOption]) -> None:
        """Refresh results without discarding the user's filter or selection."""
        selected = self.selected_option
        self._initial_value = (
            selected.value
            if selected is not None and selected in self._all_options
            else None
        )
        self._all_options = list(options)
        self._rebuild_rows(prefer_active=True)
        self._on_invalidate()

    def _selectable_indices(self) -> list[int]:
        return [
            idx
            for idx, row in enumerate(self.visible_rows)
            if row.kind == "option"
            and row.option is not None
            and not row.option.disabled
        ]

    def _rebuild_rows(self, *, prefer_active: bool) -> None:
        query = self.filter_buffer.text.strip()
        matched = [opt for opt in self._all_options if opt.matches(query)]

        if query and self._custom_option_builder is not None:
            custom = self._custom_option_builder(query)
            if custom is not None and not any(
                opt.value == custom.value and not opt.disabled for opt in matched
            ):
                matched.append(custom)

        rows: list[_DisplayRow] = []
        last_group: str | None = None
        for opt in matched:
            if opt.group and opt.group != last_group:
                rows.append(_DisplayRow(kind="header", text=opt.group))
                last_group = opt.group
            rows.append(_DisplayRow(kind="option", option=opt))

        if not rows:
            rows.append(_DisplayRow(kind="empty", text="No matching items"))

        self.visible_rows = rows
        selectable = self._selectable_indices()
        if not selectable:
            self.selected_row_index = -1
            return

        if prefer_active:
            if self._initial_value is not None:
                for idx in selectable:
                    opt = self.visible_rows[idx].option
                    if opt is not None and opt.value == self._initial_value:
                        self.selected_row_index = idx
                        return
            for idx in selectable:
                opt = self.visible_rows[idx].option
                if opt is not None and opt.active:
                    self.selected_row_index = idx
                    return
        self.selected_row_index = selectable[0]

    @property
    def selected_option(self) -> PickerOption | None:
        if 0 <= self.selected_row_index < len(self.visible_rows):
            row = self.visible_rows[self.selected_row_index]
            if row.option is not None and not row.option.disabled:
                return row.option
        return None

    def move(self, delta: int) -> None:
        selectable = self._selectable_indices()
        if not selectable:
            return
        if self.selected_row_index not in selectable:
            self.selected_row_index = selectable[0]
        else:
            pos = selectable.index(self.selected_row_index)
            self.selected_row_index = selectable[(pos + delta) % len(selectable)]
        self._on_invalidate()

    def select_row(self, row_index: int) -> bool:
        if 0 <= row_index < len(self.visible_rows):
            row = self.visible_rows[row_index]
            if (
                row.kind == "option"
                and row.option is not None
                and not row.option.disabled
            ):
                self.selected_row_index = row_index
                self._on_invalidate()
                return True
        return False

    def confirm(self) -> bool:
        option = self.selected_option
        if option is None:
            return False
        self._on_select(option.value)
        return True

    def cancel(self) -> None:
        self._on_cancel()


class InputDialog:
    """Centered modal prompt for editing a setting or securely entering an API key."""

    def __init__(
        self,
        *,
        title: str,
        prompt_label: str = "Value",
        description: str = "",
        initial_value: str = "",
        secret: bool = False,
        on_submit: Callable[[str], str | None],
        on_cancel: Callable[[], None],
        on_invalidate: Callable[[], None],
        footer_hint: str = "Enter save · Esc back",
    ) -> None:
        self.title = title
        self.prompt_label = prompt_label
        self.description = description
        self.secret = secret
        self.footer_hint = footer_hint
        self._on_submit = on_submit
        self._on_cancel = on_cancel
        self._on_invalidate = on_invalidate
        self.error_text: str = ""

        self.input_buffer = Buffer(
            document=Document(initial_value, len(initial_value)),
            multiline=False,
        )
        self.input_buffer.on_text_changed += self._on_text_changed
        self.filter_buffer = self.input_buffer

        processors: list[Processor] = [PasswordProcessor(char="•")] if secret else []
        self.input_window = Window(
            content=BufferControl(
                buffer=self.input_buffer,
                input_processors=processors,
            ),
            height=1,
            style="class:dialog.input",
        )
        # Share the same focus attribute name as PickerDialog for HarnessTUI._open_dialog.
        self.filter_window = self.input_window
        self.container: AnyContainer = self._build_container()

    def _on_text_changed(self, _buf: Buffer) -> None:
        if self.error_text:
            self.error_text = ""
            self._on_invalidate()

    def _render_status(self) -> StyleAndTextTuples:
        if self.error_text:
            return [
                (
                    "class:status.error",
                    f" {sanitize_terminal_text(self.error_text)}",
                )
            ]
        return [("class:dialog.muted", f" {self.footer_hint}")]

    def _build_container(self) -> AnyContainer:
        divider = Window(height=1, char="─", style="class:dialog.border")
        rows: list[AnyContainer] = []
        if self.description:
            rows.append(
                Window(
                    content=FormattedTextControl(
                        [
                            (
                                "class:dialog.muted",
                                f" {sanitize_terminal_text(self.description)}",
                            )
                        ]
                    ),
                    height=Dimension(min=1, max=3),
                    wrap_lines=True,
                    style="class:dialog.body",
                )
            )
            rows.append(divider)

        prefix = " key › " if self.secret else f" {self.prompt_label} › "
        rows.append(
            VSplit(
                [
                    Window(
                        content=FormattedTextControl([("class:dialog.prompt", prefix)]),
                        dont_extend_width=True,
                        height=1,
                        style="class:dialog.input",
                    ),
                    self.input_window,
                ],
                height=1,
                style="class:dialog.input",
            )
        )
        rows.append(divider)
        rows.append(
            Window(
                content=FormattedTextControl(self._render_status),
                height=1,
                style="class:dialog.body",
            )
        )
        body = HSplit(
            rows,
            width=Dimension(min=56, preferred=74, max=96),
            style="class:dialog.body",
        )
        return Frame(body=body, title=f" {self.title} ", style="class:dialog")

    def move(self, delta: int) -> None:
        del delta

    def confirm(self) -> bool:
        value = self.input_buffer.text
        err = self._on_submit(value)
        if err:
            self.error_text = err
            self._on_invalidate()
            return False
        self.input_buffer.reset()
        return True

    def cancel(self) -> None:
        self.input_buffer.reset()
        self._on_cancel()


ModalDialog = PickerDialog | InputDialog


def _fmt_opt(value: Any, fallback: str = "auto") -> str:
    if value is None or value == "":
        return fallback
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, str) and len(value) > 28:
        return value[:25] + "…"
    return str(value)


def build_settings_options(snapshot: Mapping[str, Any]) -> list[PickerOption]:
    """Build grouped interactive options for the OpenCode-style ``/settings`` modal."""
    return [
        PickerOption(
            value="defaults.provider",
            label="Default provider",
            group="Defaults",
            meta=_fmt_opt(snapshot.get("defaults.provider"), "openrouter"),
            search_text="default provider openrouter openai anthropic",
        ),
        PickerOption(
            value="defaults.model",
            label="Default model",
            group="Defaults",
            meta=_fmt_opt(snapshot.get("defaults.model"), "not set"),
            search_text="default model id",
        ),
        PickerOption(
            value="defaults.system",
            label="System prompt",
            group="Defaults",
            meta=_fmt_opt(snapshot.get("defaults.system"), "none"),
            search_text="system prompt instructions",
        ),
        PickerOption(
            value="defaults.request_timeout",
            label="Request timeout (s)",
            group="Defaults",
            meta=_fmt_opt(snapshot.get("defaults.request_timeout"), "default"),
            search_text="http timeout seconds provider",
        ),
        PickerOption(
            value="providers.llama_cpp.base_url",
            label="llama.cpp base URL",
            group="Providers",
            meta=_fmt_opt(
                snapshot.get("providers.llama_cpp.base_url"),
                "http://127.0.0.1:8080/v1",
            ),
            search_text="llama_cpp llama.cpp base url endpoint local server",
        ),
        PickerOption(
            value="permissions.mode",
            label="Permission mode",
            group="Permissions",
            meta=_fmt_opt(snapshot.get("permissions.mode"), "workspace"),
            search_text="permission mode read_only ask workspace unrestricted",
        ),
        PickerOption(
            value="context.context_window",
            label="Context window (tokens)",
            group="Context",
            meta=_fmt_opt(snapshot.get("context.context_window"), "auto"),
            search_text="context window tokens limit",
        ),
        PickerOption(
            value="context.max_output_tokens",
            label="Max output tokens",
            group="Context",
            meta=_fmt_opt(snapshot.get("context.max_output_tokens"), "auto"),
            search_text="max output tokens reserve",
        ),
        PickerOption(
            value="context.compact_threshold",
            label="Compact threshold",
            group="Context",
            meta=_fmt_opt(snapshot.get("context.compact_threshold"), "0.80"),
            search_text="compaction trigger ratio threshold",
        ),
        PickerOption(
            value="context.compact_target",
            label="Compact target",
            group="Context",
            meta=_fmt_opt(snapshot.get("context.compact_target"), "0.50"),
            search_text="compaction target ratio",
        ),
        PickerOption(
            value="budget.max_turns",
            label="Max turns",
            group="Budget",
            meta=_fmt_opt(snapshot.get("budget.max_turns"), "unlimited"),
            search_text="budget max turns",
        ),
        PickerOption(
            value="budget.max_tool_calls",
            label="Max tool calls",
            group="Budget",
            meta=_fmt_opt(snapshot.get("budget.max_tool_calls"), "unlimited"),
            search_text="budget max tool calls",
        ),
        PickerOption(
            value="budget.max_duration_seconds",
            label="Max duration (s)",
            group="Budget",
            meta=_fmt_opt(snapshot.get("budget.max_duration_seconds"), "unlimited"),
            search_text="budget timeout duration seconds",
        ),
        PickerOption(
            value="budget.max_total_tokens",
            label="Max total tokens",
            group="Budget",
            meta=_fmt_opt(snapshot.get("budget.max_total_tokens"), "unlimited"),
            search_text="budget max total tokens",
        ),
        PickerOption(
            value="retry.max_retries",
            label="Max provider retries",
            group="Reliability",
            meta=_fmt_opt(snapshot.get("retry.max_retries"), "2"),
            search_text="retry max retries attempts",
        ),
        PickerOption(
            value="retry.base_delay",
            label="Retry base delay (s)",
            group="Reliability",
            meta=_fmt_opt(snapshot.get("retry.base_delay"), "0.5"),
            search_text="retry backoff base delay",
        ),
        PickerOption(
            value="retry.max_delay",
            label="Retry max delay (s)",
            group="Reliability",
            meta=_fmt_opt(snapshot.get("retry.max_delay"), "10.0"),
            search_text="retry cap max delay",
        ),
        PickerOption(
            value="retry.jitter",
            label="Retry jitter",
            group="Reliability",
            meta=_fmt_opt(snapshot.get("retry.jitter"), "on"),
            search_text="retry jitter toggle",
        ),
        PickerOption(
            value="logging.level",
            label="Log level",
            group="Logging",
            meta=_fmt_opt(snapshot.get("logging.level"), "WARNING"),
            search_text="logging level debug info warning error",
        ),
    ]


def build_connect_provider_options(
    *,
    env: Mapping[str, str],
    auth_store: AuthStore,
    llama_cpp_base_url: str | None = None,
) -> list[PickerOption]:
    """Build grouped provider credential status options for ``/connect``."""
    saved = auth_store.load()
    keyed = ("openrouter", "anthropic", "openai", "opencode_zen")
    keyless = ("llama_cpp", "opencode_zen_free")

    options: list[PickerOption] = []
    for name in keyed:
        api_key, source = resolve_api_key(name, env=env, auth_store=auth_store)
        if source == "env":
            meta = f"env ({mask_secret(api_key)})"
            active = True
        elif name in saved:
            meta = f"saved ({mask_secret(saved[name])})"
            active = True
        else:
            meta = f"not set · {PROVIDER_API_KEY_ENV.get(name, '')}"
            active = False
        options.append(
            PickerOption(
                value=name,
                label=name,
                group="API Key Providers",
                meta=meta,
                active=active,
                search_text=f"{name} {PROVIDER_API_KEY_ENV.get(name, '')}",
            )
        )

    for name in keyless:
        has_saved = name in saved
        if name == "llama_cpp":
            effective_url = (
                env.get("LLAMA_CPP_BASE_URL", "").strip()
                or (llama_cpp_base_url or "").strip()
            )
            url_part = effective_url or "default (127.0.0.1:8080)"
            key_part = f" · key ({mask_secret(saved[name])})" if has_saved else ""
            meta = f"{url_part}{key_part}"
        else:
            meta = (
                f"saved ({mask_secret(saved[name])})"
                if has_saved
                else ("keyless" if name in KEYLESS_PROVIDERS else "local")
            )
        options.append(
            PickerOption(
                value=name,
                label=name,
                group="Local / Keyless Providers",
                meta=meta,
                active=True,
                search_text=f"{name} local keyless base url",
            )
        )
    return options


def build_model_picker_options(
    *,
    current_provider: str,
    current_model: str,
    available_providers: Iterable[str],
    recent_models: Sequence[str],
    preferred_provider: str | None = None,
    all_providers: Sequence[str] = tuple(PROVIDER_MODEL_PRESETS.keys()),
    live_models: Mapping[str, Sequence[str]] | None = None,
) -> list[PickerOption]:
    """Build grouped ``(provider, model_id)`` options for the model/provider modal."""
    configured = {p for p in available_providers if p}
    if current_provider:
        configured.add(current_provider)

    # Order: preferred/active provider first, then other configured providers, then unconfigured.
    ordered_providers: list[str] = []
    for name in [
        *([preferred_provider] if preferred_provider else []),
        *([current_provider] if current_provider else []),
        *sorted(configured),
        *all_providers,
    ]:
        if name and name not in ordered_providers:
            ordered_providers.append(name)

    options: list[PickerOption] = []
    seen: set[tuple[str, str]] = set()

    for provider in ordered_providers:
        is_configured = provider in configured
        env_hint = PROVIDER_ENV_HINT.get(provider, "")
        group_label = (
            provider
            if is_configured
            else f"{provider} (set {env_hint})"
            if env_hint
            else f"{provider} (unavailable)"
        )

        candidates: list[str] = []
        if provider == current_provider and current_model:
            candidates.append(current_model)
        if provider == current_provider:
            for item in recent_models:
                if item not in candidates:
                    candidates.append(item)
        discovered = (live_models or {}).get(provider, ())
        candidates.extend(discovered or PROVIDER_MODEL_PRESETS.get(provider, ()))

        for model_id in candidates:
            key = (provider, model_id)
            if key in seen:
                continue
            seen.add(key)
            is_active = provider == current_provider and model_id == current_model
            meta = (
                "active"
                if is_active
                else ("unconfigured" if not is_configured else provider)
            )
            options.append(
                PickerOption(
                    value=key,
                    label=model_id,
                    group=group_label,
                    meta=meta,
                    active=is_active,
                    disabled=not is_configured,
                    search_text=f"{provider}/{model_id}",
                )
            )
    return options


def build_custom_model_option(
    query: str,
    *,
    current_provider: str,
    available_providers: Iterable[str],
) -> PickerOption | None:
    """Allow typing a custom ``model`` or ``provider/model`` directly in the model dialog."""
    cleaned = query.strip()
    if not cleaned:
        return None
    configured = {p for p in available_providers if p}
    if current_provider:
        configured.add(current_provider)
    if not configured:
        return None

    provider = current_provider or min(configured)
    model_id = cleaned
    if "/" in cleaned:
        prefix, rest = cleaned.split("/", 1)
        prefix_lower = prefix.strip().lower()
        if prefix_lower in configured and rest.strip():
            provider = prefix_lower
            model_id = rest.strip()
    return PickerOption(
        value=(provider, model_id),
        label=f"Use custom: {provider}/{model_id}",
        group="Custom",
        meta="enter",
        search_text=cleaned,
    )


def build_session_picker_options(
    store: SessionStore,
    *,
    active_session_id: str | None,
) -> list[PickerOption]:
    """Build filterable options for workspace sessions plus '+ New session'."""
    options: list[PickerOption] = [
        PickerOption(
            value=NEW_SESSION_SENTINEL,
            label="+ New session",
            group="Actions",
            meta="start fresh",
            search_text="new fresh conversation",
        )
    ]

    for session_id in store.list_sessions():
        is_active = session_id == active_session_id
        try:
            tree = store.load(session_id)
            path = tree.path()
            latest = next(reversed(tree.entries.values()))
            saved_model = tree.model()
            msg_count = sum(1 for entry in path if isinstance(entry, MessageEntry))
            first_user = ""
            for entry in path:
                if isinstance(entry, MessageEntry) and entry.data.role == "user":
                    first_user = " ".join(entry.data.text.split())
                    if first_user:
                        break
            snippet = first_user[:44] + ("…" if len(first_user) > 44 else "")
            label = snippet or f"Session {session_id[:12]}"
            stamp = latest.timestamp.strftime("%Y-%m-%d %H:%M")
            meta = f"{session_id[:8]} · {msg_count} msgs · {stamp}"
            options.append(
                PickerOption(
                    value=session_id,
                    label=label,
                    group="Workspace Sessions",
                    meta=meta,
                    active=is_active,
                    search_text=f"{session_id} {saved_model.provider} {saved_model.model} {first_user}",
                )
            )
        except OSError, SessionError:
            options.append(
                PickerOption(
                    value=session_id,
                    label=f"Session {session_id[:12]} (unreadable)",
                    group="Workspace Sessions",
                    meta="corrupted",
                    active=is_active,
                    disabled=True,
                )
            )
    return options


def _short_text(text: str, limit: int = 38) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "…"


def build_mcp_picker_options(
    configured: Mapping[str, McpServerConfig],
    runtime_infos: Sequence[McpServerInfo],
    *,
    connecting: frozenset[str] = frozenset(),
) -> list[PickerOption]:
    """Build grouped modal options for the interactive ``/mcp`` server manager."""
    info_by_name: dict[str, McpServerInfo] = {info.name: info for info in runtime_infos}
    all_names = sorted({*configured.keys(), *info_by_name.keys()})

    options: list[PickerOption] = [
        PickerOption(
            value=MCP_ADD_SENTINEL,
            label="+ Add MCP server",
            group="Actions",
            meta="stdio command or HTTP URL",
            search_text="add new mcp server stdio http url command",
        )
    ]
    if any(cfg.enabled for cfg in configured.values()):
        options.append(
            PickerOption(
                value=MCP_RECONNECT_ALL_SENTINEL,
                label="Reconnect all enabled servers",
                group="Actions",
                meta="refresh tools live",
                search_text="reconnect reload refresh all mcp servers",
            )
        )

    for name in all_names:
        cfg = configured.get(name)
        info = info_by_name.get(name)
        transport = (
            cfg.transport
            if cfg is not None
            else (info.transport if info is not None else "stdio")
        )
        target_summary = ""
        if cfg is not None:
            target_summary = (
                cfg.url
                if cfg.url
                else " ".join([cfg.command or "", *cfg.args]).strip()
            )
        elif info is not None:
            target_summary = (
                info.url
                if info.url
                else " ".join([info.command, *info.args]).strip()
            )

        is_connected = info is not None and info.error is None
        if name in connecting:
            meta = f"{transport} · connecting…"
            active = False
        elif cfg is not None and not cfg.enabled:
            meta = f"{transport} · disabled"
            active = False
        elif info is not None and info.error:
            meta = f"error · {_short_text(info.error, 28)}"
            active = False
        elif is_connected and info is not None:
            count = len(info.tools)
            unit = "tool" if count == 1 else "tools"
            meta = f"{transport} · connected ({count} {unit})"
            active = True
        else:
            meta = f"{transport} · disconnected"
            active = False

        tool_search = " ".join(info.tools) if info is not None else ""
        options.append(
            PickerOption(
                value=("server", name),
                label=name,
                group="MCP Servers",
                meta=meta,
                active=active,
                search_text=f"{name} {transport} {target_summary} {tool_search}",
            )
        )

    return options


def build_mcp_transport_options() -> list[PickerOption]:
    """Build transport choices when adding a new MCP server."""
    return [
        PickerOption(
            value="stdio",
            label="Local command (stdio)",
            group="Transport",
            meta="uvx · npx · python · binary",
            search_text="local stdio command subprocess uvx npx python",
        ),
        PickerOption(
            value="http",
            label="Remote server (Streamable HTTP)",
            group="Transport",
            meta="https://... endpoint",
            search_text="remote http https url streamable sse",
        ),
    ]


def build_mcp_server_actions(
    name: str,
    config: McpServerConfig | None,
    info: McpServerInfo | None,
) -> list[PickerOption]:
    """Build management actions for a selected MCP server."""
    group = f"MCP: {name}"
    actions: list[PickerOption] = []

    if info is not None:
        detail_meta = (
            "view error details"
            if info.error
            else f"{len(info.tools)} tool(s)"
        )
        actions.append(
            PickerOption(
                value="inspect",
                label="Inspect tools & status",
                group=group,
                meta=detail_meta,
                search_text="inspect tools list details error status",
            )
        )

    if config is not None:
        if config.enabled:
            actions.append(
                PickerOption(
                    value="reconnect",
                    label="Reconnect server",
                    group=group,
                    meta="restart & rediscover tools",
                    search_text="reconnect connect restart reload refresh",
                )
            )
        actions.append(
            PickerOption(
                value="toggle",
                label="Disable server" if config.enabled else "Enable & connect server",
                group=group,
                meta="currently enabled" if config.enabled else "currently disabled",
                search_text="enable disable toggle",
            )
        )
        if config.transport == "http":
            actions.append(
                PickerOption(
                    value="edit_target",
                    label="Edit server URL",
                    group=group,
                    meta=_short_text(config.url or "", 30),
                    search_text="edit url endpoint",
                )
            )
            hdr_count = len(config.headers)
            actions.append(
                PickerOption(
                    value="edit_kv",
                    label="Edit HTTP headers",
                    group=group,
                    meta=f"{hdr_count} header(s)" if hdr_count else "none",
                    search_text="edit headers auth token bearer",
                )
            )
        else:
            cmd_preview = " ".join([config.command or "", *config.args]).strip()
            actions.append(
                PickerOption(
                    value="edit_target",
                    label="Edit command & arguments",
                    group=group,
                    meta=_short_text(cmd_preview, 30),
                    search_text="edit command args binary",
                )
            )
            env_count = len(config.env)
            actions.append(
                PickerOption(
                    value="edit_kv",
                    label="Edit environment variables",
                    group=group,
                    meta=f"{env_count} var(s)" if env_count else "none",
                    search_text="edit env environment variables secret token",
                )
            )
        actions.append(
            PickerOption(
                value="remove",
                label="Remove server",
                group=group,
                meta="disconnect & delete from config.toml",
                search_text="remove delete uninstall disconnect",
            )
        )
    elif info is not None:
        actions.append(
            PickerOption(
                value="disconnect",
                label="Disconnect runtime server",
                group=group,
                meta="unregister tools",
                search_text="disconnect remove",
            )
        )

    return actions


def build_skills_picker_options(
    registry: SkillRegistry,
    *,
    active_skills: frozenset[str],
    user_skills_dir: Path | None = None,
) -> list[PickerOption]:
    """Build grouped modal options for the interactive ``/skill`` manager."""
    dir_hint = str(user_skills_dir) if user_skills_dir is not None else "~/.config/rath/skills"
    options: list[PickerOption] = [
        PickerOption(
            value=SKILL_CREATE_SENTINEL,
            label="+ Create global skill",
            group="Actions",
            meta="write new SKILL.md",
            search_text="create add new global skill markdown",
        ),
        PickerOption(
            value=SKILL_IMPORT_SENTINEL,
            label="+ Import global skill",
            group="Actions",
            meta="local path or git URL",
            search_text="import install add global skill path folder file git github url",
        ),
        PickerOption(
            value=SKILL_RELOAD_SENTINEL,
            label="Reload skills from disk",
            group="Actions",
            meta="rescan global & workspace",
            search_text="reload refresh rescan skills",
        ),
    ]
    if active_skills:
        options.append(
            PickerOption(
                value=SKILL_CLEAR_SENTINEL,
                label=f"Deactivate all active skills ({len(active_skills)})",
                group="Actions",
                meta="clear session skills",
                search_text="clear deactivate disable all active skills",
            )
        )

    skills = registry.list_skills()
    global_skills = [s for s in skills if s.source == "user"]
    other_skills = [s for s in skills if s.source != "user"]

    global_group = f"Global Skills ({_short_text(dir_hint, 36)})"
    for skill in global_skills:
        is_active = skill.name.lower() in active_skills
        desc = _short_text(skill.description, 34)
        meta = f"active · {desc}" if is_active else desc
        options.append(
            PickerOption(
                value=("skill", skill.name),
                label=skill.name,
                group=global_group,
                meta=meta,
                active=is_active,
                search_text=f"{skill.name} global user {skill.description}",
            )
        )

    for skill in other_skills:
        is_active = skill.name.lower() in active_skills
        desc = _short_text(skill.description, 28)
        prefix = f"active · {skill.source}" if is_active else skill.source
        options.append(
            PickerOption(
                value=("skill", skill.name),
                label=skill.name,
                group="Workspace & Custom Skills",
                meta=f"{prefix} · {desc}",
                active=is_active,
                search_text=f"{skill.name} {skill.source} {skill.description}",
            )
        )

    return options


def build_skill_actions(
    meta: SkillMetadata,
    *,
    is_active: bool,
) -> list[PickerOption]:
    """Build management actions for a selected Markdown skill."""
    group = f"Skill: {meta.name} ({meta.source})"
    actions: list[PickerOption] = [
        PickerOption(
            value="toggle",
            label="Deactivate in this session" if is_active else "Activate in this session",
            group=group,
            meta="unset for this session" if is_active else "inject into prompt",
            search_text="activate deactivate toggle enable disable",
        ),
        PickerOption(
            value="view",
            label="Inspect SKILL.md",
            group=group,
            meta=f"{len(meta.resources)} resource(s)" if meta.resources else "view instructions",
            search_text="view inspect read preview instructions",
        ),
    ]
    if meta.source == "user":
        actions.append(
            PickerOption(
                value="edit",
                label="Edit global skill",
                group=group,
                meta="update description & instructions",
                search_text="edit update modify description instructions",
            )
        )
        actions.append(
            PickerOption(
                value="remove",
                label="Remove global skill",
                group=group,
                meta="delete from global skills dir",
                search_text="remove delete uninstall global",
            )
        )
    else:
        actions.append(
            PickerOption(
                value="promote",
                label="Copy to global skills",
                group=group,
                meta="make available in all workspaces",
                search_text="copy promote install global",
            )
        )
    return actions
