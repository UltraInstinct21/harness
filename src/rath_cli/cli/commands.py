"""Interactive slash commands, autocompletion, and inline auto-suggestions."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from prompt_toolkit.auto_suggest import AutoSuggest, Suggestion
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document

from rath_cli.agent import AgentState
from rath_cli.cli.render import TerminalRenderer
from rath_cli.cli.sessions import Conversation, resolve_id, select, tree_lines
from rath_cli.context import ContextBuilder, ContextError
from rath_cli.mcp import McpManager
from rath_cli.permissions import ApprovalHandler, PermissionMode, PermissionPolicy
from rath_cli.session import SessionError
from rath_cli.skills import LoadedSkill, SkillRegistry
from rath_cli.tools import ToolRegistry

COMMAND_DESCRIPTIONS: dict[str, str] = {
    "/help": "Show commands and keybindings",
    "/model": "Show or switch the active model",
    "/models": "Browse live provider models",
    "/settings": "Open interactive settings window (saved to config.toml)",
    "/connect": "Securely add or remove provider API keys",
    "/new": "Start a fresh conversation",
    "/sessions": "Open session picker dialog",
    "/resume": "Resume a session (picker or ID)",
    "/copy": "Copy selection or last response",
    "/mouse": "Toggle mouse capture for native copy",
    "/export": "Export active history as JSONL",
    "/tree": "Show entry IDs and branches",
    "/branch": "Fork at an entry ID",
    "/branches": "List branch tips",
    "/switch": "Switch to a branch tip",
    "/todos": "Inspect the task checklist",
    "/diff": "Review workspace and session changes",
    "/timing": "Inspect response timings",
    "/retry": "Resubmit the latest cancelled prompt",
    "/tools": "List available tools",
    "/mcp": "Manage MCP servers (add, toggle, inspect, remove)",
    "/skill": "Manage global & workspace skills or activate one",
    "/skills": "Open interactive global & workspace skills manager",
    "/context": "Estimate the active model input",
    "/compact": "Summarize older messages locally",
    "/usage": "Show session token usage",
    "/permissions": "Show or switch permission mode",
    "/exit": "Exit Rath",
}

SLASH_COMMANDS: tuple[str, ...] = tuple(COMMAND_DESCRIPTIONS.keys())

PERMISSION_MODE_DESCRIPTIONS: dict[str, str] = {
    "read_only": "Read files only; writes and shell denied",
    "ask": "Ask before writes and shell commands",
    "workspace": "Allow workspace files; ask before shell",
    "unrestricted": "Allow all tools without asking",
}

VALID_PERMISSION_MODES: frozenset[str] = frozenset(PERMISSION_MODE_DESCRIPTIONS.keys())

DEFAULT_MODEL_SUGGESTIONS: tuple[str, ...] = (
    "anthropic/claude-sonnet-4-20250514",
    "openai/gpt-4o",
    "openai/gpt-4o-mini",
)


@dataclass
class SessionContext:
    """Mutable interactive session settings updated by slash commands."""

    provider_name: str
    model_id: str
    state: AgentState
    policy: PermissionPolicy
    tools: ToolRegistry
    approval_handler: ApprovalHandler | None = None
    conversation: Conversation | None = None
    context_builder: Callable[[], ContextBuilder] | None = None
    available_providers: frozenset[str] = frozenset()
    recent_models: list[str] = field(default_factory=list)
    skills: SkillRegistry | None = None
    active_skills: dict[str, LoadedSkill] = field(default_factory=dict)
    mcp_manager: McpManager | None = None

    def __post_init__(self) -> None:
        if self.model_id and self.model_id not in self.recent_models:
            self.recent_models.append(self.model_id)

    def model_candidates(self) -> list[str]:
        candidates: list[str] = []
        for item in (*self.recent_models, *DEFAULT_MODEL_SUGGESTIONS):
            if item not in candidates:
                candidates.append(item)
        return candidates

    def skill_candidates(self) -> list[str]:
        if self.skills is None:
            return []
        return [s.name for s in self.skills.list_skills()]


class SlashCommandCompleter(Completer):
    """Context-aware completer for slash commands and their arguments."""

    def __init__(
        self,
        *,
        model_candidates: Callable[[], list[str]] | None = None,
        skill_candidates: Callable[[], list[str]] | None = None,
    ) -> None:
        self._model_candidates = model_candidates
        self._skill_candidates = skill_candidates

    def get_completions(
        self,
        document: Document,
        complete_event: CompleteEvent,
    ) -> Iterable[Completion]:
        text = document.text_before_cursor
        if not text.startswith("/"):
            return

        # 1. Completing the command name itself (no whitespace yet)
        if " " not in text:
            prefix = text.lower()
            for cmd, desc in COMMAND_DESCRIPTIONS.items():
                if cmd.startswith(prefix):
                    yield Completion(
                        text=cmd,
                        start_position=-len(text),
                        display=cmd,
                        display_meta=desc,
                    )
            return

        # 2. Completing command arguments
        cmd_part, _, arg_part = text.partition(" ")
        cmd = cmd_part.lower()
        arg = arg_part.lstrip()

        if cmd == "/permissions":
            lowered = arg.lower()
            for mode, desc in PERMISSION_MODE_DESCRIPTIONS.items():
                if mode.startswith(lowered):
                    yield Completion(
                        text=mode,
                        start_position=-len(arg),
                        display=mode,
                        display_meta=desc,
                    )
            return

        if cmd == "/model":
            candidates = (
                self._model_candidates()
                if self._model_candidates is not None
                else list(DEFAULT_MODEL_SUGGESTIONS)
            )
            lowered = arg.lower()
            for candidate in candidates:
                if candidate.lower().startswith(lowered):
                    yield Completion(
                        text=candidate,
                        start_position=-len(arg),
                        display=candidate,
                        display_meta="model",
                    )
            return

        if cmd in ("/skill", "/skills") and self._skill_candidates is not None:
            lowered = arg.lower()
            for candidate in (*self._skill_candidates(), "clear"):
                if candidate.lower().startswith(lowered):
                    yield Completion(
                        text=candidate,
                        start_position=-len(arg),
                        display=candidate,
                        display_meta="skill" if candidate != "clear" else "deactivate all",
                    )


class SlashAutoSuggest(AutoSuggest):
    """Fish-style inline grey ghost auto-suggestions for slash commands & args."""

    def __init__(
        self,
        *,
        model_candidates: Callable[[], list[str]] | None = None,
        skill_candidates: Callable[[], list[str]] | None = None,
    ) -> None:
        self._model_candidates = model_candidates
        self._skill_candidates = skill_candidates

    def get_suggestion(
        self,
        buffer: Buffer,
        document: Document,
    ) -> Suggestion | None:
        text = document.text_before_cursor
        if not text.startswith("/") or "\n" in text:
            return None

        if " " not in text:
            lowered = text.lower()
            for cmd in SLASH_COMMANDS:
                if cmd.startswith(lowered) and cmd != lowered:
                    suffix = cmd[len(text) :]
                    if cmd in ("/permissions", "/model", "/skill"):
                        suffix += " "
                    return Suggestion(suffix)
            return None

        cmd_part, _, arg_part = text.partition(" ")
        cmd = cmd_part.lower()
        arg = arg_part.lstrip()

        if cmd == "/permissions":
            lowered = arg.lower()
            for mode in PERMISSION_MODE_DESCRIPTIONS:
                if mode.startswith(lowered) and mode != lowered:
                    return Suggestion(mode[len(arg) :])
            return None

        if cmd == "/model":
            candidates = (
                self._model_candidates()
                if self._model_candidates is not None
                else list(DEFAULT_MODEL_SUGGESTIONS)
            )
            lowered = arg.lower()
            for candidate in candidates:
                if (
                    candidate.lower().startswith(lowered)
                    and candidate.lower() != lowered
                ):
                    return Suggestion(candidate[len(arg) :])
            return None

        if cmd == "/skill" and self._skill_candidates is not None:
            lowered = arg.lower()
            for candidate in self._skill_candidates():
                if (
                    candidate.lower().startswith(lowered)
                    and candidate.lower() != lowered
                ):
                    return Suggestion(candidate[len(arg) :])
            return None

        return None


def handle_slash_command(
    raw_line: str,
    ctx: SessionContext,
    renderer: TerminalRenderer,
) -> bool:
    """Handle one slash command line.

    Returns ``True`` to keep the interactive loop running, or ``False`` to exit.
    """
    parts = raw_line.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/exit":
        return False

    if cmd == "/help":
        renderer.render_help()
        return True

    if cmd == "/settings":
        renderer.render_info(
            "Open the interactive TUI to edit settings via /settings (or edit ~/.config/rath/config.toml)."
        )
        return True

    if cmd in ("/connect", "/auth"):
        renderer.render_info(
            "Open the interactive TUI to securely manage API keys via /connect (stored in ~/.config/rath/auth.json)."
        )
        return True

    if cmd in (
        "/sessions",
        "/resume",
        "/export",
        "/tree",
        "/branch",
        "/branches",
        "/switch",
    ):
        try:
            _session_command(cmd, arg, ctx, renderer)
        except (OSError, SessionError) as exc:
            renderer.render_error(str(exc))
        return True

    if cmd == "/new":
        if ctx.conversation:
            ctx.conversation = Conversation(
                ctx.conversation.store, Path(ctx.conversation.workspace)
            )
        ctx.state = AgentState()
        ctx.active_skills.clear()
        ctx.policy = PermissionPolicy(
            mode=ctx.policy.mode,
            tool_overrides=ctx.policy.tool_overrides,
            approval_handler=ctx.approval_handler,
        )
        renderer.render_info("Started a new conversation.")
        return True

    if cmd == "/tools":
        renderer.render_tools(ctx.tools)
        return True

    if cmd == "/mcp":
        servers = ctx.mcp_manager.list_servers() if ctx.mcp_manager is not None else []
        renderer.render_mcp_servers(servers)
        return True

    if cmd in ("/skill", "/skills"):
        registry = ctx.skills
        if registry is None:
            renderer.render_info("No skills registry configured.")
            return True
        if not arg or arg.lower() == "list":
            renderer.render_skills(registry, active=frozenset(ctx.active_skills))
            return True
        if arg.lower() == "clear":
            count = len(ctx.active_skills)
            ctx.active_skills.clear()
            renderer.render_info(
                f"Deactivated {count} skill(s)." if count else "No active skills."
            )
            return True
        if arg.lower().startswith("off "):
            target = arg[4:].strip().lower()
            removed = ctx.active_skills.pop(target, None)
            if removed is None:
                renderer.render_error(f"Skill {target!r} is not currently active.")
            else:
                renderer.render_info(f"Deactivated skill '{removed.metadata.name}'.")
            return True
        try:
            loaded = registry.load(arg)
        except (KeyError, ValueError, OSError) as exc:
            renderer.render_error(str(exc))
            return True
        ctx.active_skills[loaded.metadata.name.lower()] = loaded
        trunc_note = " (truncated)" if loaded.truncated else ""
        renderer.render_info(
            f"Activated skill '{loaded.metadata.name}' "
            f"({loaded.metadata.source}, {len(loaded.instructions)} chars{trunc_note})."
        )
        return True

    if cmd in ("/context", "/compact"):
        if not ctx.provider_name or not ctx.model_id:
            renderer.render_error(
                "No model configured yet. Use /connect and /model first."
            )
            return True
        if not ctx.context_builder:
            renderer.render_error("Context settings unavailable.")
            return True
        if arg:
            renderer.render_error("Use /context, /compact or /compact llm.")
            return True
        builder = ctx.context_builder()
        try:
            if cmd == "/compact":
                old = ctx.state.summary, ctx.state.compacted_count
                if builder.compact(ctx.state, force=True):
                    if ctx.conversation:
                        try:
                            ctx.conversation.save_summary(ctx.state)
                        except SessionError, OSError:
                            ctx.state.summary, ctx.state.compacted_count = old
                            raise
                    renderer.render_info(
                        "Compacted older messages. Full history retained."
                    )
                else:
                    renderer.render_info("No older messages to compact further.")
            renderer.render_info(builder.report(ctx.state))
            if ctx.state.last_usage and ctx.state.last_usage.prompt_tokens is not None:
                renderer.render_info(
                    f"Last provider input · {ctx.state.last_usage.prompt_tokens} tokens"
                )
        except (ContextError, SessionError, OSError) as exc:
            renderer.render_error(str(exc))
        return True

    if cmd == "/usage":
        renderer.render_usage_summary(
            ctx.state.total_usage,
            turns=ctx.state.turns,
            tool_calls=ctx.state.tool_calls_executed,
            message_count=len(ctx.state.messages),
            model=ctx.model_id,
            metrics_by_turn=ctx.state.summaries,
        )
        return True

    if cmd == "/model":
        if not arg:
            if not ctx.provider_name or not ctx.model_id:
                renderer.render_info(
                    "No model configured yet. Use /connect and /model to select one."
                )
            else:
                renderer.render_info(f"active model: {ctx.provider_name}/{ctx.model_id}")
            return True
        next_provider = ctx.provider_name
        next_model = arg
        if "/" in arg:
            prefix, rest = arg.split("/", 1)
            prefix_lower = prefix.strip().lower()
            if (
                prefix_lower in ctx.available_providers
                and prefix_lower != ctx.provider_name
                and rest.strip()
            ):
                next_provider = prefix_lower
                next_model = rest.strip()
        if not next_provider:
            renderer.render_error(
                "No provider active yet. Use /connect and /model, or pass /model <provider>/<model>."
            )
            return True
        if ctx.conversation and ctx.conversation.session_id:
            try:
                ctx.conversation.prepare(ctx.state, next_provider, next_model)
            except (OSError, SessionError) as exc:
                renderer.render_error(str(exc))
                return True
        ctx.provider_name = next_provider
        ctx.model_id = next_model
        if next_model not in ctx.recent_models:
            ctx.recent_models.insert(0, next_model)
        renderer.render_info(f"switched model to {ctx.provider_name}/{ctx.model_id}")
        return True

    if cmd == "/permissions":
        if not arg:
            renderer.render_permissions(ctx.policy)
            return True
        mode_name = arg.lower()
        if mode_name not in VALID_PERMISSION_MODES:
            renderer.render_error(
                f"Invalid permission mode {arg!r}. "
                f"Valid modes: {', '.join(sorted(VALID_PERMISSION_MODES))}"
            )
            return True
        ctx.policy = PermissionPolicy(
            mode=cast(PermissionMode, mode_name),
            tool_overrides=ctx.policy.tool_overrides,
            approval_handler=ctx.approval_handler,
        )
        renderer.render_permissions(ctx.policy)
        return True

    renderer.render_error(
        f"Unknown command {cmd!r}. Type /help for available commands."
    )
    return True


def _session_command(
    cmd: str, arg: str, ctx: SessionContext, renderer: TerminalRenderer
) -> None:
    current = ctx.conversation
    if not current:
        raise SessionError("Session storage unavailable.")
    store = current.store
    if cmd == "/sessions":
        ids = store.list_sessions()
        if not ids:
            renderer.render_info("No saved sessions in this workspace.")
        for key in ids:
            mark = "*" if key == current.session_id else " "
            try:
                tree = store.load(key)
                latest = next(reversed(tree.entries.values()))
                renderer.render_info(
                    f"{mark} {key}  {latest.timestamp:%Y-%m-%d %H:%M} UTC  {tree.model().model}"
                )
            except OSError, SessionError:
                renderer.render_info(f"{mark} {key}  unreadable")
        return
    if cmd == "/export":
        path = (
            Path(arg).expanduser()
            if arg
            else Path(f"session-{ctx.state.session_id}.jsonl")
        )
        if not path.is_absolute():
            path = Path(current.workspace) / path
        current.export(path)
        renderer.render_info(f"Exported active history to {path}")
        return
    if cmd == "/resume":
        tree = select(store, arg)
    else:
        tree = current.tree()
        if cmd in ("/tree", "/branches"):
            renderer.render_info("Active entry marked *")
            for line in tree_lines(tree, leaves_only=cmd == "/branches"):
                renderer.render_info(line)
            return
        if not arg:
            raise SessionError(f"Usage: {cmd} <entry-id>. See /tree or /branches.")
        choices = (
            list(tree.leaves)
            if cmd == "/switch"
            else [k for k, v in tree.entries.items() if v.type != "switch"]
        )
        key = resolve_id(arg, choices)
        tree.active = key
    saved = tree.model()
    if (
        saved.provider != ctx.provider_name
        and saved.provider not in ctx.available_providers
    ):
        raise SessionError(
            f"Configure credentials for {saved.provider} before resuming."
        )
    state = tree.resume()
    if cmd == "/branch":
        tree = store.branch(tree.root.id, tree.active)
    elif cmd == "/switch":
        tree = store.switch(tree.root.id, tree.active)
    ctx.conversation = Conversation(store, Path(current.workspace), tree)
    ctx.state = state
    ctx.provider_name = saved.provider
    ctx.model_id = saved.model
    if saved.model not in ctx.recent_models:
        ctx.recent_models.insert(0, saved.model)
    ctx.policy = PermissionPolicy(
        mode=ctx.policy.mode,
        tool_overrides=ctx.policy.tool_overrides,
        approval_handler=ctx.approval_handler,
    )
    renderer.render_info(
        f"Session {tree.root.id} · entry {tree.active[:12]} · {len(state.messages)} messages"
    )
    if cmd in ("/branch", "/switch"):
        renderer.render_info("Branch navigation leaves files untouched.")
