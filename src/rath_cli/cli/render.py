"""Monochrome dark-mode Rich renderer for AgentEvents, Markdown, and CLI views."""

import io
from collections.abc import Mapping, Sequence
from pathlib import Path

from rich import box
from rich.console import Console, RenderableType
from rich.markdown import Markdown
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from rath_cli.accounting import estimate_cost_usd
from rath_cli.agent import (
    AgentEvent,
    AgentTextDeltaEvent,
    MessageCompletedEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
)
from rath_cli.agent.events import RunMetrics
from rath_cli.cli.review import numbered_patch
from rath_cli.cli.theme import (
    MONOCHROME_CODE_THEME,
    MONOCHROME_THEME,
    sanitize_terminal_text,
)
from rath_cli.mcp import McpServerInfo
from rath_cli.permissions import PermissionPolicy
from rath_cli.skills import SkillRegistry
from rath_cli.tools import AskUserArgs, ToolRegistry
from rath_cli.types import ToolCallBlock, Usage

_MAX_ARG_PREVIEW_CHARS = 120
_MAX_DIFF_LINES = 40
_MAX_ERROR_PREVIEW_CHARS = 300


def build_markdown(text: str) -> Markdown:
    """Create a monochrome dark-mode Rich Markdown renderable from sanitized text."""
    return Markdown(
        sanitize_terminal_text(text),
        code_theme=MONOCHROME_CODE_THEME,
        inline_code_lexer="text",
    )


def render_to_ansi(renderable: RenderableType, *, width: int = 80) -> str:
    """Render any Rich renderable to monochrome truecolor ANSI text."""
    buf = io.StringIO()
    console = Console(
        file=buf,
        theme=MONOCHROME_THEME,
        force_terminal=True,
        color_system="truecolor",
        highlight=False,
        width=max(40, width),
        height=25,
    )
    console.print(renderable)
    return buf.getvalue()


def _format_tool_args(arguments: dict[str, object]) -> str:
    if not arguments:
        return ""
    parts: list[str] = []
    for key, value in arguments.items():
        raw = sanitize_terminal_text(repr(value))
        if len(raw) > 60:
            raw = raw[:57] + "..."
        parts.append(f"{key}={raw}")
    joined = ", ".join(parts)
    if len(joined) > _MAX_ARG_PREVIEW_CHARS:
        return joined[: _MAX_ARG_PREVIEW_CHARS - 3] + "..."
    return joined


def _render_diff_text(diff_output: str) -> Text:
    lines = diff_output.splitlines()
    text = numbered_patch("\n".join(lines[:_MAX_DIFF_LINES]))
    if len(lines) > _MAX_DIFF_LINES:
        text.append(f"\n… {len(lines) - _MAX_DIFF_LINES} more lines", style="muted")
    return text


class TerminalRenderer:
    """Renders AgentEvents and Markdown cleanly to a monochrome dark-mode Rich console."""

    def __init__(
        self,
        *,
        console: Console | None = None,
        err_console: Console | None = None,
        render_markdown_on_complete: bool = True,
    ) -> None:
        self.console = (
            console
            if console is not None
            else Console(theme=MONOCHROME_THEME, highlight=False)
        )
        self.err_console = (
            err_console
            if err_console is not None
            else Console(theme=MONOCHROME_THEME, stderr=True, highlight=False)
        )
        self._render_markdown_on_complete = render_markdown_on_complete
        self._streaming_text = False
        self._buffered_text: list[str] = []

    def _end_text_stream(self) -> None:
        if self._streaming_text:
            self.console.print()
            self._streaming_text = False

    def render_markdown(self, text: str) -> None:
        cleaned = sanitize_terminal_text(text).strip()
        if not cleaned:
            return
        self.console.print(build_markdown(cleaned))

    def render_user_prompt(self, prompt: str) -> None:
        line = Text("\n› ", style="accent")
        line.append(sanitize_terminal_text(prompt), style="primary")
        self.console.print(line)

    def render_banner(
        self,
        *,
        provider: str,
        model: str,
        workspace: Path,
        permission_mode: str,
    ) -> None:
        header = Text()
        header.append("Rath", style="accent")
        header.append("  ·  ", style="muted")
        header.append(f"{provider}/{model}", style="primary")
        header.append("  ·  ", style="muted")
        header.append(permission_mode, style="secondary")

        sub = Text()
        sub.append(str(workspace), style="muted")
        sub.append("  ·  ", style="border")
        sub.append("/help for commands · Ctrl+C cancel · Ctrl+D exit", style="muted")

        self.console.print(header)
        self.console.print(sub)
        self.console.print(Rule(style="border"))

    def render_event(self, event: AgentEvent) -> None:
        match event:
            case AgentTextDeltaEvent(text=delta):
                safe = sanitize_terminal_text(delta)
                if not safe:
                    return
                self._buffered_text.append(safe)
                if not self._render_markdown_on_complete:
                    if not self._streaming_text:
                        self.console.print()
                        self._streaming_text = True
                    self.console.print(Text(safe, style="primary"), end="")

            case MessageCompletedEvent(message=msg):
                self._end_text_stream()
                if self._render_markdown_on_complete:
                    full_text = "".join(self._buffered_text) or msg.text
                    self._buffered_text.clear()
                    if full_text.strip():
                        self.console.print()
                        self.render_markdown(full_text)
                else:
                    self._buffered_text.clear()

            case ToolExecutionStartedEvent(tool_call=call):
                self._end_text_stream()
                line = Text("  ▸ ", style="muted")
                line.append(call.name, style="tool.name")
                args_str = _format_tool_args(call.arguments)
                if args_str:
                    line.append(f"({args_str})", style="tool.args")
                self.console.print(line)

            case ToolExecutionCompletedEvent(tool_name=name, result=result):
                self._end_text_stream()
                if result.failed:
                    line = Text("  × ", style="status.error")
                    line.append(f" {name} ", style="status.error")
                    preview = sanitize_terminal_text(result.content).strip()
                    if len(preview) > _MAX_ERROR_PREVIEW_CHARS:
                        preview = preview[: _MAX_ERROR_PREVIEW_CHARS - 3] + "..."
                    line.append(f"  {preview}", style="secondary")
                    self.console.print(line)
                else:
                    line = Text("  ✓ ", style="status.ok")
                    line.append(name, style="secondary")
                    self.console.print(line)
                    if name == "edit_file" and "--- a/" in result.content:
                        diff_start = result.content.find("--- a/")
                        diff_body = result.content[diff_start:]
                        self.console.print(
                            Panel(
                                _render_diff_text(diff_body),
                                box=box.SIMPLE,
                                border_style="border",
                                padding=(0, 2),
                            )
                        )
                    elif name == "todo_write" and result.content.strip():
                        self.console.print(
                            Panel(
                                Text(
                                    sanitize_terminal_text(result.content.strip()),
                                    style="secondary",
                                ),
                                box=box.SIMPLE,
                                border_style="border",
                                padding=(0, 2),
                            )
                        )

            case RunCompletedEvent(
                stop_reason=reason,
                turns=turns,
                total_usage=usage,
            ):
                self._end_text_stream()
                if self._buffered_text:
                    leftover = "".join(self._buffered_text)
                    self._buffered_text.clear()
                    if self._render_markdown_on_complete and leftover.strip():
                        self.console.print()
                        self.render_markdown(leftover)
                if reason != "completed":
                    self.console.print(
                        Text(f"  [stopped: {reason}]", style="status.warn")
                    )
                self.render_usage_inline(usage, turns=turns)

            case RunCancelledEvent():
                self._end_text_stream()
                self._buffered_text.clear()
                self.console.print(
                    Text(
                        "  [cancelled] · /retry to resubmit · completed actions remain in effect",
                        style="muted",
                    )
                )

            case RunFailedEvent(error=err):
                self._end_text_stream()
                self._buffered_text.clear()
                safe_err = sanitize_terminal_text(err)
                line = Text(" error ", style="status.error")
                line.append(f" {safe_err}", style="primary")
                self.err_console.print(line)

    def render_usage_inline(
        self,
        usage: Usage,
        *,
        turns: int = 0,
        tok_per_sec: float | None = None,
    ) -> None:
        in_tok = usage.prompt_tokens or 0
        out_tok = usage.completion_tokens or 0
        total = usage.total_tokens or (in_tok + out_tok)
        speed = (
            f"{tok_per_sec:.0f} tok/s · "
            if tok_per_sec is not None and tok_per_sec >= 100.0
            else (f"{tok_per_sec:.1f} tok/s · " if tok_per_sec is not None else "")
        )
        footer = Text(
            f"  {speed}{in_tok} in · {out_tok} out · {total} total tokens",
            style="muted",
        )
        self.console.print(footer)

    def render_approval_box(self, call: ToolCallBlock) -> None:
        self._end_text_stream()
        body = Text()
        body.append(call.name, style="accent")
        args_str = _format_tool_args(call.arguments)
        if args_str:
            body.append(f"\n{args_str}", style="secondary")
        self.console.print(
            Panel(
                body,
                title="[secondary]approval required[/secondary]",
                title_align="left",
                border_style="border",
                box=box.SQUARE,
                padding=(0, 1),
            )
        )

    def render_question_box(self, args: AskUserArgs) -> None:
        self._end_text_stream()
        body = Text()
        body.append(sanitize_terminal_text(args.question), style="primary")
        if args.options:
            for idx, option in enumerate(args.options, start=1):
                body.append(f"\n  {idx}. ", style="accent")
                body.append(sanitize_terminal_text(option), style="secondary")
            body.append(
                f"\n\nEnter 1-{len(args.options)} or type a custom reply (Ctrl+C to skip)",
                style="muted",
            )
        self.console.print(
            Panel(
                body,
                title="[secondary]question[/secondary]",
                title_align="left",
                border_style="border",
                box=box.SQUARE,
                padding=(0, 1),
            )
        )

    def render_help(self) -> None:
        table = Table(
            box=box.SIMPLE,
            border_style="border",
            header_style="accent",
            show_edge=False,
        )
        table.add_column("Command", style="primary", no_wrap=True)
        table.add_column("Description", style="secondary")

        rows = [
            ("/help", "Show commands and keybindings (Ctrl+X h)"),
            (
                "/model [name]",
                "Browse live models (/models, Ctrl+X m) or switch directly",
            ),
            (
                "/settings",
                "Open interactive settings window & save to config.toml (Ctrl+X s)",
            ),
            (
                "/connect",
                "Securely add or remove provider API keys in 0600 auth.json (Ctrl+X k)",
            ),
            ("/new", "Start a fresh conversation and reset session usage (Ctrl+X n)"),
            ("/sessions", "Open session picker dialog (Ctrl+X l)"),
            ("/resume [id]", "Open session picker or resume a unique ID prefix"),
            ("/copy", "Copy selected text or last response to clipboard (Ctrl+X y)"),
            ("/mouse", "Toggle mouse capture for native terminal selection"),
            ("/export [path]", "Save active history to a new JSONL file (Ctrl+X x)"),
            ("/tree", "Show session entries and branches"),
            ("/branch <id>", "Fork at an entry without changing files"),
            ("/branches", "List branch tips"),
            ("/switch <id>", "Switch to a branch tip"),
            ("/diff", "Review Git changes and recorded edits"),
            ("/todos", "Inspect the full task checklist (Ctrl+T)"),
            ("/retry", "Resubmit the latest cancelled prompt"),
            ("/timing", "Inspect model, tool and approval timings"),
            ("/tools", "List available tools"),
            ("/mcp", "Manage MCP servers interactively (Ctrl+X p) or /mcp list"),
            (
                "/skill [name|off <name>|clear]",
                "Manage global & workspace skills (Ctrl+X g) or activate one",
            ),
            ("/context", "Estimate input and reserved output tokens"),
            (
                "/compact [llm]",
                "Local excerpts by default (Ctrl+X c). llm makes a billed model call",
            ),
            ("/usage", "Show cumulative token usage and tool counts"),
            (
                "/permissions [mode]",
                "Show or switch permission mode (read_only, ask, workspace, unrestricted)",
            ),
            ("/exit", "Exit the CLI (Ctrl+X q / Ctrl+D)"),
        ]
        for cmd, desc in rows:
            table.add_row(cmd, desc)

        self.console.print(table)
        self.console.print(
            Text(
                "  OpenCode keys (leader Ctrl+X): m models · s settings · k connect/keys · p mcp · g skills · l sessions · n new · y copy · "
                "d latest tool · D all tools · c compact · x export · h help · q quit\n"
                "  Direct keys: F2/Shift+F2 cycle models · drag text to copy · click tool / "
                "Ctrl+O latest · Alt+↑/↓ focus · Enter expand · Ctrl+F details · Ctrl+R raw · Ctrl+P commands · PgUp/Dn scroll · Ctrl+G bottom · Ctrl+C cancel",
                style="muted",
            )
        )

    def render_tools(self, registry: ToolRegistry) -> None:
        table = Table(
            box=box.SIMPLE,
            border_style="border",
            header_style="accent",
            show_edge=False,
        )
        table.add_column("Tool", style="primary", no_wrap=True)
        table.add_column("Description", style="secondary")

        for spec in registry.to_specs():
            table.add_row(spec.name, spec.description)
        self.console.print(table)

    def render_skills(
        self,
        registry: SkillRegistry,
        *,
        active: frozenset[str] = frozenset(),
    ) -> None:
        skills = registry.list_skills()
        if not skills:
            self.render_info(
                "No skills discovered. Add <name>/SKILL.md under skills/, .rath/skills/, or ~/.config/rath/skills/."
            )
            return
        table = Table(
            box=box.SIMPLE,
            border_style="border",
            header_style="accent",
            show_edge=False,
        )
        table.add_column("Skill", style="primary", no_wrap=True)
        table.add_column("Source", style="muted", no_wrap=True)
        table.add_column("Description", style="secondary")
        for skill in skills:
            marker = "* " if skill.name.lower() in active else "  "
            table.add_row(f"{marker}{skill.name}", skill.source, skill.description)
        self.console.print(table)

    def render_mcp_servers(self, servers: Sequence[McpServerInfo]) -> None:
        if not servers:
            self.render_info(
                "No MCP servers configured. Use /mcp in the TUI or add [mcp_servers.<name>] in config.toml."
            )
            return
        table = Table(
            box=box.SIMPLE,
            border_style="border",
            header_style="accent",
            show_edge=False,
        )
        table.add_column("Server", style="primary", no_wrap=True)
        table.add_column("Status", style="muted", no_wrap=True)
        table.add_column("Details", style="secondary")
        for server in servers:
            if server.error:
                table.add_row(server.name, "error", sanitize_terminal_text(server.error))
            else:
                tools_summary = ", ".join(server.tools) if server.tools else "no tools"
                table.add_row(server.name, f"connected ({len(server.tools)})", tools_summary)
        self.console.print(table)

    def render_usage_summary(
        self,
        usage: Usage,
        *,
        turns: int,
        tool_calls: int,
        message_count: int,
        model: str | None = None,
        metrics_by_turn: Mapping[int, RunMetrics] | None = None,
    ) -> None:
        table = Table(
            box=box.SIMPLE,
            border_style="border",
            show_header=False,
            show_edge=False,
        )
        table.add_column("Metric", style="muted")
        table.add_column("Value", style="primary")
        in_tok = usage.prompt_tokens or 0
        out_tok = usage.completion_tokens or 0
        total = usage.total_tokens or (in_tok + out_tok)
        table.add_row("Messages", str(message_count))
        table.add_row("Turns", str(turns))
        table.add_row("Tool calls", str(tool_calls))
        table.add_row("Input tokens", f"{in_tok} (reported)")
        table.add_row("Output tokens", f"{out_tok} (reported)")
        if usage.cached_tokens is not None:
            table.add_row("Cached input", f"{usage.cached_tokens} (reported)")
        if usage.reasoning_tokens is not None:
            table.add_row("Reasoning output", f"{usage.reasoning_tokens} (reported)")
        table.add_row("Total tokens", f"{total} (reported)")
        if model is not None:
            cost = estimate_cost_usd(model, usage)
            if cost is not None:
                table.add_row("Estimated cost", f"${cost:.4f} USD (estimated)")
            else:
                table.add_row("Estimated cost", "n/a (unlisted model)")
        if metrics_by_turn:
            elapsed = sum(m.elapsed for m in metrics_by_turn.values())
            model_s = sum(m.model for m in metrics_by_turn.values())
            tool_s = sum(m.tools for m in metrics_by_turn.values())
            table.add_row(
                "Elapsed time",
                f"{elapsed:.2f}s (model {model_s:.2f}s · tools {tool_s:.2f}s)",
            )
        self.console.print(table)

    def render_permissions(self, policy: PermissionPolicy) -> None:
        approved = ", ".join(sorted(policy.session_approved)) or "none"
        text = Text()
        text.append("  mode: ", style="muted")
        text.append(policy.mode, style="accent")
        text.append("  ·  session approved: ", style="muted")
        text.append(approved, style="secondary")
        self.console.print(text)

    def render_info(self, message: str) -> None:
        self.console.print(
            Text(f"  {sanitize_terminal_text(message)}", style="secondary")
        )

    def render_error(self, message: str) -> None:
        line = Text(" error ", style="status.error")
        line.append(f" {sanitize_terminal_text(message)}", style="primary")
        self.err_console.print(line)
