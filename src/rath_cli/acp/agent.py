"""ACP Agent adapter exposing Harness over the Agent Client Protocol."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import acp
from acp import schema as acp_schema
from acp.interfaces import Client

from rath_cli.acp.mapping import (
    VALID_ACP_MODES,
    build_permission_options,
    event_to_session_updates,
    extract_prompt_text,
    history_to_session_updates,
    map_permission_outcome,
    map_stop_reason,
    session_mode_state,
    tool_kind_for,
    tool_title,
)
from rath_cli.agent import (
    Agent,
    AgentConfig,
    AgentState,
    ExecutionBudget,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
)
from rath_cli.cli.sessions import Conversation
from rath_cli.config import HarnessConfig
from rath_cli.context import project_instructions
from rath_cli.hooks import HookRegistry
from rath_cli.permissions import (
    ApprovalHandler,
    ApprovalOutcome,
    PermissionMode,
    PermissionPolicy,
    PolicyAction,
)
from rath_cli.provider.base import ContextWindowProbe, ModelProvider
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore, SessionError
from rath_cli.skills import SkillRegistry, make_load_skill_tool
from rath_cli.tools import ToolRegistry, register_builtin_tools
from rath_cli.types import ToolCallBlock

_logger = logging.getLogger("rath_cli.acp")


@dataclass
class _AcpSession:
    session_id: str
    cwd: Path
    state: AgentState
    conversation: Conversation
    runtime: LocalRuntime
    tools: ToolRegistry
    skills: SkillRegistry
    policy: PermissionPolicy
    project_instructions: str | None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active_task: asyncio.Task[acp.PromptResponse] | None = None


class HarnessAcpAgent:
    """ACP adapter keeping core Harness completely decoupled from ACP types."""

    def __init__(
        self,
        *,
        provider: ModelProvider | None = None,
        provider_factory: Callable[[], ModelProvider] | None = None,
        provider_name: str,
        model_id: str,
        config: HarnessConfig | None = None,
        permission_mode: PermissionMode | None = None,
        tool_overrides: Mapping[str, PolicyAction] | None = None,
        sessions_dir: Path | None = None,
        secrets: tuple[str, ...] = (),
        hooks: HookRegistry | None = None,
        allow_outside_workspace: bool = False,
        extra_tools_registrar: Callable[[ToolRegistry], None] | None = None,
    ) -> None:
        if provider is None and provider_factory is None:
            raise ValueError("Either provider or provider_factory must be provided.")
        self._provider = provider
        self._provider_factory = provider_factory
        self._provider_entered = False
        self._provider_name = provider_name
        self._model_id = model_id
        self._config = config if config is not None else HarnessConfig()
        self._default_mode: PermissionMode = (
            permission_mode
            if permission_mode is not None
            else self._config.permissions.mode
        )
        self._tool_overrides: dict[str, PolicyAction] = dict(
            tool_overrides
            if tool_overrides is not None
            else self._config.permissions.tool_overrides
        )
        self._sessions_dir = sessions_dir or (
            Path(self._config.sessions.dir) if self._config.sessions.dir else None
        )
        self._secrets = secrets
        self._hooks = hooks if hooks is not None else HookRegistry()
        self._allow_outside_workspace = allow_outside_workspace
        self._extra_tools_registrar = extra_tools_registrar
        self._conn: Client | None = None
        self._sessions: dict[str, _AcpSession] = {}

    def on_connect(self, conn: Client) -> None:
        self._conn = conn

    async def _ensure_provider(self) -> ModelProvider:
        if self._provider is None:
            assert self._provider_factory is not None
            self._provider = self._provider_factory()
        if not self._provider_entered and hasattr(self._provider, "__aenter__"):
            await self._provider.__aenter__()
            self._provider_entered = True
        return self._provider

    async def aclose(self) -> None:
        """Close the active provider and cancel any lingering tasks."""
        for session in self._sessions.values():
            if session.active_task is not None and not session.active_task.done():
                session.active_task.cancel()
        if (
            self._provider is not None
            and self._provider_entered
            and hasattr(self._provider, "__aexit__")
        ):
            await self._provider.__aexit__(None, None, None)
            self._provider_entered = False

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: acp_schema.ClientCapabilities | None = None,
        client_info: acp_schema.Implementation | None = None,
        **kwargs: Any,
    ) -> acp.InitializeResponse:
        del protocol_version, client_capabilities, client_info, kwargs
        return acp.InitializeResponse(
            protocol_version=acp.PROTOCOL_VERSION,
            agent_capabilities=acp_schema.AgentCapabilities(
                load_session=True,
                prompt_capabilities=acp_schema.PromptCapabilities(
                    embedded_context=True
                ),
            ),
            agent_info=acp_schema.Implementation(
                name="rath",
                title="Rath Coding Agent",
                version="0.1.3",
            ),
        )

    def _make_approval_handler(self, session_id: str) -> ApprovalHandler:
        async def _request_remote_approval(call: ToolCallBlock) -> ApprovalOutcome:
            if self._conn is None:
                return "deny"
            response = await self._conn.request_permission(
                session_id=session_id,
                tool_call=acp_schema.ToolCallUpdate(
                    tool_call_id=call.id,
                    title=tool_title(call),
                    name=call.name,
                    kind=tool_kind_for(call.name),
                    status="pending",
                    raw_input=dict(call.arguments),
                ),
                options=build_permission_options(),
            )
            return map_permission_outcome(response)

        return _request_remote_approval

    def _build_session(
        self,
        *,
        workspace: Path,
        conversation: Conversation,
        state: AgentState,
    ) -> _AcpSession:
        runtime = LocalRuntime(
            workspace, allow_outside_workspace=self._allow_outside_workspace
        )
        tools = register_builtin_tools(
            ToolRegistry(),
            runtime,
            on_todos_update=lambda items: setattr(state, "todos", items),
        )
        skills = SkillRegistry.discover(workspace=workspace)
        if len(skills) > 0:
            tools.register(make_load_skill_tool(skills), overwrite=True)
        if self._extra_tools_registrar is not None:
            self._extra_tools_registrar(tools)

        policy = PermissionPolicy(
            mode=self._default_mode,
            tool_overrides=self._tool_overrides,
            approval_handler=self._make_approval_handler(state.session_id),
        )
        return _AcpSession(
            session_id=state.session_id,
            cwd=workspace,
            state=state,
            conversation=conversation,
            runtime=runtime,
            tools=tools,
            skills=skills,
            policy=policy,
            project_instructions=project_instructions(workspace),
        )

    @staticmethod
    def _validate_cwd(cwd: str) -> Path:
        path = Path(cwd).expanduser().resolve()
        if not path.is_dir():
            raise acp.RequestError.invalid_params(
                {"cwd": f"Workspace directory does not exist: {cwd}"}
            )
        return path

    async def new_session(
        self,
        cwd: str,
        additional_directories: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        system_prompt: Any = None,
        config_options: list[Any] | None = None,
        **kwargs: Any,
    ) -> acp.NewSessionResponse:
        del additional_directories, mcp_servers, system_prompt, config_options, kwargs
        workspace = self._validate_cwd(cwd)
        store = JsonlSessionStore.for_workspace(
            workspace,
            secrets=self._secrets,
            base_dir=self._sessions_dir,
        )
        conversation = Conversation(store, workspace)
        state = AgentState()
        conversation.prepare(state, self._provider_name, self._model_id)
        session = self._build_session(
            workspace=workspace,
            conversation=conversation,
            state=state,
        )
        self._sessions[session.session_id] = session
        return acp.NewSessionResponse(
            session_id=session.session_id,
            modes=session_mode_state(session.policy.mode),
        )

    async def load_session(
        self,
        cwd: str,
        session_id: str,
        mcp_servers: list[Any] | None = None,
        additional_directories: list[str] | None = None,
        system_prompt: Any = None,
        config_options: list[Any] | None = None,
        **kwargs: Any,
    ) -> acp.LoadSessionResponse:
        del mcp_servers, additional_directories, system_prompt, config_options, kwargs
        workspace = self._validate_cwd(cwd)
        store = JsonlSessionStore.for_workspace(
            workspace,
            secrets=self._secrets,
            base_dir=self._sessions_dir,
        )
        try:
            tree = store.load(session_id)
            state = tree.resume()
        except (SessionError, OSError) as exc:
            raise acp.RequestError.session_not_found(session_id) from exc

        conversation = Conversation(store, workspace, tree)
        session = self._build_session(
            workspace=workspace,
            conversation=conversation,
            state=state,
        )
        self._sessions[session.session_id] = session

        if self._conn is not None:
            for update in history_to_session_updates(state.messages):
                await self._conn.session_update(
                    session_id=session.session_id,
                    update=update,
                )

        return acp.LoadSessionResponse(
            modes=session_mode_state(session.policy.mode),
        )

    async def set_session_mode(
        self,
        session_id: str,
        mode_id: str,
        **kwargs: Any,
    ) -> acp.SetSessionModeResponse:
        del kwargs
        session = self._sessions.get(session_id)
        if session is None:
            raise acp.RequestError.session_not_found(session_id)
        norm = mode_id.strip().lower()
        if norm not in VALID_ACP_MODES:
            raise acp.RequestError.invalid_params(
                {"mode_id": f"Unsupported mode {mode_id!r}"}
            )
        new_mode = cast(PermissionMode, norm)
        session.policy = PermissionPolicy(
            mode=new_mode,
            tool_overrides=session.policy.tool_overrides,
            approval_handler=self._make_approval_handler(session.session_id),
        )
        if self._conn is not None:
            await self._conn.session_update(
                session_id=session.session_id,
                update=acp_schema.CurrentModeUpdate(
                    session_update="current_mode_update",
                    current_mode_id=new_mode,
                ),
            )
        return acp.SetSessionModeResponse()

    def _agent_config(self, session: _AcpSession) -> AgentConfig:
        cfg = self._config
        return AgentConfig(
            model=self._model_id,
            system=cfg.defaults.system,
            project_instructions=session.project_instructions,
            context_window=cfg.context.context_window,
            model_windows=dict(cfg.context.model_windows),
            compact_threshold=cfg.context.compact_threshold,
            compact_target=cfg.context.compact_target,
            compact_mode=cfg.context.compact_mode,
            max_tokens=cfg.context.max_output_tokens,
            max_provider_retries=cfg.retry.max_retries,
            retry_base_delay=cfg.retry.base_delay,
            max_retry_delay_seconds=cfg.retry.max_delay,
            retry_jitter=cfg.retry.jitter,
            budget=ExecutionBudget(
                max_turns=cfg.budget.max_turns,
                max_tool_calls=cfg.budget.max_tool_calls,
                max_duration_seconds=cfg.budget.max_duration_seconds,
                max_total_tokens=cfg.budget.max_total_tokens,
                max_tool_output_chars=cfg.budget.max_tool_output_chars,
            ),
        )

    async def _execute_prompt(
        self,
        session: _AcpSession,
        prompt_text: str,
    ) -> acp.PromptResponse:
        provider = await self._ensure_provider()
        if self._config.context.context_window is None and isinstance(
            provider, ContextWindowProbe
        ):
            await provider.probe_context_window(self._model_id)

        agent = Agent(
            provider=provider,
            config=self._agent_config(session),
            tools=session.tools,
            permission_policy=session.policy,
            hooks=self._hooks,
        )
        session.conversation.prepare(session.state, self._provider_name, self._model_id)

        stop_reason = None
        cancelled = False
        try:
            async with aclosing(agent.run(prompt_text, state=session.state)) as stream:
                async for event in stream:
                    session.conversation.record(event, session.state)
                    if self._conn is not None:
                        for update in event_to_session_updates(
                            event, todos=session.state.todos
                        ):
                            await self._conn.session_update(
                                session_id=session.session_id,
                                update=update,
                            )
                    if isinstance(event, RunCompletedEvent):
                        stop_reason = event.stop_reason
                    elif isinstance(event, RunCancelledEvent):
                        cancelled = True
                    elif isinstance(event, RunFailedEvent):
                        if self._conn is not None:
                            await self._conn.session_update(
                                session_id=session.session_id,
                                update=acp_schema.AgentMessageChunk(
                                    session_update="agent_message_chunk",
                                    content=acp_schema.TextContentBlock(
                                        type="text",
                                        text=f"\n[Error: {event.error}]",
                                    ),
                                ),
                            )
                        return acp.PromptResponse(stop_reason="end_turn")
        except asyncio.CancelledError:
            session.conversation.record(
                RunCancelledEvent(
                    run_id=session.state.run_id,
                    turns=session.state.turns,
                    total_usage=session.state.total_usage,
                ),
                session.state,
            )
            return acp.PromptResponse(stop_reason="cancelled")

        return acp.PromptResponse(
            stop_reason=map_stop_reason(stop_reason, cancelled=cancelled)
        )

    async def prompt(
        self,
        session_id: str,
        prompt: list[Any],
        **kwargs: Any,
    ) -> acp.PromptResponse:
        del kwargs
        session = self._sessions.get(session_id)
        if session is None:
            raise acp.RequestError.session_not_found(session_id)

        prompt_text = extract_prompt_text(prompt)
        if not prompt_text:
            return acp.PromptResponse(stop_reason="end_turn")

        async with session.lock:
            task = asyncio.create_task(self._execute_prompt(session, prompt_text))
            session.active_task = task
            try:
                return await task
            except asyncio.CancelledError:
                return acp.PromptResponse(stop_reason="cancelled")
            finally:
                session.active_task = None

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        del kwargs
        session = self._sessions.get(session_id)
        if session is None:
            return
        task = session.active_task
        if task is not None and not task.done():
            _logger.info(
                "Cancelling ACP session %s",
                session_id,
                extra={"event": "acp_cancel", "session_id": session_id},
            )
            task.cancel()
