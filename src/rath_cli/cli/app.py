"""Typer CLI entry point dispatching interactive TUI and headless execution."""

import asyncio
import os
import sys
import tempfile
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal

import typer
from dotenv import load_dotenv
from pydantic import SecretStr, ValidationError
from rich.text import Text

from rath_cli.agent import (
    Agent,
    AgentConfig,
    AgentState,
    ExecutionBudget,
    build_session_system_prompt,
)
from rath_cli.auth import (
    KEYLESS_PROVIDERS,
    PROVIDER_API_KEY_ENV,
    AuthStore,
    default_auth_path,
    legacy_auth_path,
    resolve_api_key,
)
from rath_cli.cli.commands import VALID_PERMISSION_MODES
from rath_cli.cli.headless import (
    EXIT_CANCELLED,
    EXIT_ERROR,
    run_headless,
)
from rath_cli.cli.render import TerminalRenderer
from rath_cli.cli.sessions import Conversation, select
from rath_cli.cli.tui import HarnessTUI
from rath_cli.config import (
    ProviderEndpointConfig,
    default_user_config_path,
    load_config,
)
from rath_cli.context import project_instructions
from rath_cli.extensions import ExtensionContext, ExtensionManager, ExtensionTrustError
from rath_cli.hooks import HookRegistry
from rath_cli.mcp import McpManager
from rath_cli.observability import configure_logging
from rath_cli.permissions import PermissionPolicy
from rath_cli.provider import ProviderConfig, create_default_registry
from rath_cli.provider.base import ContextWindowProbe
from rath_cli.runtime import LocalRuntime
from rath_cli.session import JsonlSessionStore, SessionError
from rath_cli.skills import (
    LoadedSkill,
    SkillRegistry,
    default_user_skills_dir,
    make_load_skill_tool,
)
from rath_cli.tools import ToolRegistry, register_builtin_tools

_API_KEY_ENV: dict[str, str] = dict(PROVIDER_API_KEY_ENV)

_BASE_URL_ENV: dict[str, str] = {"llama_cpp": "LLAMA_CPP_BASE_URL"}
_KEYLESS_PROVIDERS = KEYLESS_PROVIDERS

app = typer.Typer(
    name="rath",
    help=(
        "Rath — You steer. Intelligence drives. "
        "Open-source, provider-agnostic coding agent harness."
    ),
    add_completion=False,
    no_args_is_help=False,
)


def resolve_provider_and_model(
    *,
    model_arg: str | None,
    provider_arg: str | None,
    env: Mapping[str, str],
    auth_store: AuthStore | None = None,
) -> tuple[str, str, str]:
    """Resolve ``(provider_name, model_id, api_key)`` from CLI flags, env vars, and auth store.

    Supports both explicit ``--provider`` and ``--model provider/model`` syntax,
    while preserving OpenRouter model slugs containing ``/`` (e.g.
    ``anthropic/claude-sonnet-4``) when OpenRouter is the active provider.
    """
    raw_model = (model_arg or env.get("MODEL_ID") or "").strip()
    if not raw_model:
        raise ValueError(
            "No model specified. Run 'rath' interactively to configure via /connect and /model, "
            "pass --model <model>, or set MODEL_ID in your .env file."
        )

    explicit_provider = (provider_arg or "").strip().lower()
    env_provider = env.get("PROVIDER", "").strip().lower()

    if explicit_provider:
        provider_name = explicit_provider
        model_id = raw_model
        # ``-m provider/model`` combined with an explicit/default provider
        # must not keep the prefix as part of the model ID (config defaults
        # inject a provider even when the user only passed -m). A whitelisted
        # provider prefix wins over the injected default, mirroring the
        # no-explicit-provider branch below.
        if "/" in raw_model:
            prefix, rest = raw_model.split("/", 1)
            prefix_lower = prefix.strip().lower()
            if rest.strip() and prefix_lower in (
                explicit_provider,
                "openrouter",
                "llama_cpp",
                "opencode_zen",
                "opencode_zen_free",
            ):
                provider_name = prefix_lower
                model_id = rest.strip()
    elif "/" in raw_model:
        prefix, rest = raw_model.split("/", 1)
        prefix_lower = prefix.strip().lower()
        if prefix_lower in _API_KEY_ENV and rest.strip():
            has_prefix_key = bool(
                resolve_api_key(prefix_lower, env=env, auth_store=auth_store)[0]
            )
            if prefix_lower in (
                "openrouter",
                "llama_cpp",
                "opencode_zen",
                "opencode_zen_free",
            ) or (not env_provider and has_prefix_key):
                provider_name = prefix_lower
                model_id = rest.strip()
            else:
                provider_name = env_provider or "openrouter"
                model_id = raw_model
        else:
            provider_name = env_provider or "openrouter"
            model_id = raw_model
    else:
        provider_name = env_provider or "openrouter"
        model_id = raw_model

    key_var = _API_KEY_ENV.get(provider_name)
    if key_var is None:
        supported = ", ".join(sorted(_API_KEY_ENV))
        raise ValueError(
            f"Unknown provider {provider_name!r}. Supported providers: {supported}"
        )

    api_key, _ = resolve_api_key(provider_name, env=env, auth_store=auth_store)
    if (
        not api_key
        and provider_name == "opencode_zen"
        and (model_id == "big-pickle" or model_id.lower().endswith("-free"))
    ):
        # No Zen key configured: a free-tier model needs none, so route it
        # through the keyless free lane instead of failing on the paid one.
        provider_name = "opencode_zen_free"
    if not api_key and provider_name not in _KEYLESS_PROVIDERS:
        raise ValueError(
            f"Environment variable {key_var} (or saved key via /connect) is required "
            f"for provider {provider_name!r}."
        )

    return provider_name, model_id, api_key


def _resolve_request_timeout(
    provider_name: str,
    timeout_arg: float | None,
    env: Mapping[str, str],
) -> float | None:
    if timeout_arg is not None:
        return timeout_arg
    env_keys = (
        ("LLAMA_CPP_TIMEOUT", "PROVIDER_TIMEOUT")
        if provider_name == "llama_cpp"
        else ("PROVIDER_TIMEOUT",)
    )
    for key in env_keys:
        raw = env.get(key, "").strip()
        if not raw:
            continue
        try:
            value = float(raw)
        except ValueError as exc:
            raise ValueError(f"{key} must be a positive number, got {raw!r}.") from exc
        if value <= 0:
            raise ValueError(f"{key} must be greater than 0, got {raw!r}.")
        return value
    return None


_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR"})


def _provider_config(
    provider_name: str,
    api_key: str,
    env: Mapping[str, str],
    *,
    timeout: float | None = None,
    endpoint: ProviderEndpointConfig | None = None,
    default_timeout: float | None = None,
) -> ProviderConfig:
    base_url_env = _BASE_URL_ENV.get(provider_name)
    base_url = (env.get(base_url_env, "").strip() if base_url_env else "") or (
        endpoint.base_url if endpoint is not None else None
    )
    resolved_timeout = _resolve_request_timeout(provider_name, timeout, env)
    if resolved_timeout is None and endpoint is not None:
        resolved_timeout = endpoint.timeout
    if resolved_timeout is None:
        resolved_timeout = default_timeout
    extra_headers = (
        dict(endpoint.extra_headers)
        if endpoint is not None and endpoint.extra_headers
        else {}
    )
    return ProviderConfig(
        provider=provider_name,
        api_key=SecretStr(api_key),
        base_url=base_url or None,
        timeout=resolved_timeout,
        extra_headers=extra_headers,
    )


@app.command()
def cli(
    directory: Annotated[
        Path | None,
        typer.Argument(
            help="Optional workspace directory for this session (defaults to current working directory).",
        ),
    ] = None,
    continue_session: Annotated[
        bool, typer.Option("--continue", help="Resume the latest workspace session.")
    ] = False,
    session: Annotated[
        str | None,
        typer.Option(
            "--session", help="Resume a workspace session by ID or unique prefix."
        ),
    ] = None,
    prompt: Annotated[
        str | None,
        typer.Option(
            "--prompt",
            "-p",
            help="Run a single non-interactive prompt and exit.",
        ),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option(
            "--model",
            "-m",
            help="Model identifier or provider/model (defaults to MODEL_ID env).",
        ),
    ] = None,
    provider: Annotated[
        str | None,
        typer.Option(
            "--provider",
            help="Provider name (openrouter, llama_cpp, opencode_zen, openai, anthropic).",
        ),
    ] = None,
    workspace: Annotated[
        Path | None,
        typer.Option(
            "--workspace",
            "-w",
            help="Workspace root directory for file and shell tools (default: cwd).",
        ),
    ] = None,
    permission_mode: Annotated[
        str | None,
        typer.Option(
            "--permission-mode",
            help="Tool permission mode: read_only, ask, workspace, or unrestricted.",
        ),
    ] = None,
    output: Annotated[
        str,
        typer.Option(
            "--output",
            "-o",
            help="Headless output format: text or jsonl.",
        ),
    ] = "text",
    system: Annotated[
        str | None,
        typer.Option(
            "--system",
            help="Optional system prompt.",
        ),
    ] = None,
    context_window: Annotated[
        int | None,
        typer.Option(
            "--context-window",
            min=128,
            help="Override the model context window in tokens.",
        ),
    ] = None,
    compact_threshold: Annotated[
        float | None,
        typer.Option(
            "--compact-threshold",
            help="Auto-compaction trigger ratio of input budget (0 < value < 1).",
        ),
    ] = None,
    compact_target: Annotated[
        float | None,
        typer.Option(
            "--compact-target",
            help="Target input budget ratio retained after compaction (0 < value < compact-threshold).",
        ),
    ] = None,
    max_output_tokens: Annotated[
        int | None,
        typer.Option(
            "--max-output-tokens", min=1, help="Reserve tokens for each response."
        ),
    ] = None,
    request_timeout: Annotated[
        float | None,
        typer.Option(
            "--request-timeout",
            help="HTTP timeout in seconds per model request (defaults to 300s for llama_cpp, 60s otherwise).",
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            help="Path to user configuration TOML file.",
        ),
    ] = None,
    env_file: Annotated[
        Path | None,
        typer.Option(
            "--env-file",
            help="Optional .env file to load before resolving environment variables.",
        ),
    ] = None,
    log_level: Annotated[
        str | None,
        typer.Option(
            "--log-level",
            help="Structured log level: DEBUG, INFO, WARNING, or ERROR.",
        ),
    ] = None,
    log_file: Annotated[
        Path | None,
        typer.Option(
            "--log-file",
            help="Write structured JSONL logs to this file.",
        ),
    ] = None,
    skill: Annotated[
        list[str] | None,
        typer.Option(
            "--skill",
            help="Activate one or more discovered Markdown skills by name.",
        ),
    ] = None,
    skills_dir: Annotated[
        Path | None,
        typer.Option(
            "--skills-dir",
            help="Additional directory to discover Markdown skills from.",
        ),
    ] = None,
    allow_outside_workspace: Annotated[
        bool,
        typer.Option(
            "--allow-outside-workspace",
            help="Allow file tools to access paths outside --workspace (for containerized benchmarks).",
        ),
    ] = False,
    max_turns: Annotated[
        int | None,
        typer.Option(
            "--max-turns",
            min=1,
            help="Optional maximum model turns per run (unlimited by default).",
        ),
    ] = None,
    max_tool_calls: Annotated[
        int | None,
        typer.Option(
            "--max-tool-calls",
            min=1,
            help="Optional maximum tool calls per run (unlimited by default).",
        ),
    ] = None,
    max_duration: Annotated[
        float | None,
        typer.Option(
            "--max-duration",
            min=0.1,
            help="Optional wall-clock timeout in seconds per run (unlimited by default).",
        ),
    ] = None,
    max_total_tokens: Annotated[
        int | None,
        typer.Option(
            "--max-total-tokens",
            min=1,
            help="Optional total token budget per run (unlimited by default).",
        ),
    ] = None,
) -> None:
    """Run Rath interactively or in headless mode (-p / piped stdin)."""
    renderer = TerminalRenderer()
    if env_file is not None:
        expanded_env = env_file.expanduser()
        if not expanded_env.is_file():
            renderer.render_error(f"Environment file not found: {env_file}")
            raise typer.Exit(code=EXIT_ERROR)
        load_dotenv(expanded_env, override=False)
    user_config_path = (
        config.expanduser() if config is not None else default_user_config_path(os.environ)
    )
    user_env_file = user_config_path.parent / ".env"
    if user_env_file.is_file() and not user_env_file.is_symlink():
        load_dotenv(user_env_file, override=False)
    auth_store = AuthStore(
        default_auth_path(os.environ),
        fallback_path=legacy_auth_path(os.environ),
    )

    output_fmt = output.strip().lower()
    if output_fmt not in ("text", "jsonl"):
        renderer.render_error(f"Invalid --output {output!r}. Choose 'text' or 'jsonl'.")
        raise typer.Exit(code=EXIT_ERROR)

    if config is not None and not config.expanduser().is_file():
        renderer.render_error(f"Configuration file not found: {config}")
        raise typer.Exit(code=EXIT_ERROR)

    if permission_mode is not None:
        raw_perm = permission_mode.strip().lower()
        if raw_perm not in VALID_PERMISSION_MODES:
            renderer.render_error(
                f"Invalid permission mode {raw_perm!r}. "
                f"Choose from: {', '.join(sorted(VALID_PERMISSION_MODES))}"
            )
            raise typer.Exit(code=EXIT_ERROR)
        permission_mode = raw_perm

    if log_level is not None:
        norm_level = log_level.strip().upper()
        if norm_level not in _VALID_LOG_LEVELS:
            renderer.render_error(
                f"Invalid --log-level {log_level!r}. "
                f"Choose from: {', '.join(sorted(_VALID_LOG_LEVELS))}"
            )
            raise typer.Exit(code=EXIT_ERROR)
        log_level = norm_level

    if compact_threshold is not None and not (0.0 < compact_threshold < 1.0):
        renderer.render_error(
            f"Invalid --compact-threshold {compact_threshold!r}. Must be between 0 and 1."
        )
        raise typer.Exit(code=EXIT_ERROR)
    if compact_target is not None and not (0.0 < compact_target < 1.0):
        renderer.render_error(
            f"Invalid --compact-target {compact_target!r}. Must be between 0 and 1."
        )
        raise typer.Exit(code=EXIT_ERROR)
    if request_timeout is not None and request_timeout <= 0:
        renderer.render_error(
            f"Invalid --request-timeout {request_timeout!r}. Must be greater than 0."
        )
        raise typer.Exit(code=EXIT_ERROR)

    if (
        directory is not None
        and workspace is not None
        and directory.expanduser().resolve() != workspace.expanduser().resolve()
    ):
        renderer.render_error(
            "Pass either a positional workspace directory or --workspace, not two different paths."
        )
        raise typer.Exit(code=EXIT_ERROR)

    workspace_path = (workspace or directory or Path.cwd()).expanduser().resolve()
    workspace_env_file = workspace_path / ".env"
    if workspace_env_file.is_file() and not workspace_env_file.is_symlink():
        load_dotenv(workspace_env_file, override=False)

    cli_overrides: dict[str, Any] = {}
    defaults_override: dict[str, Any] = {}
    if provider is not None:
        defaults_override["provider"] = provider
    if model is not None:
        defaults_override["model"] = model
    if system is not None:
        defaults_override["system"] = system
    if request_timeout is not None:
        defaults_override["request_timeout"] = request_timeout
    if defaults_override:
        cli_overrides["defaults"] = defaults_override

    context_override: dict[str, Any] = {}
    if context_window is not None:
        context_override["context_window"] = context_window
    if max_output_tokens is not None:
        context_override["max_output_tokens"] = max_output_tokens
    if compact_threshold is not None:
        context_override["compact_threshold"] = compact_threshold
    if compact_target is not None:
        context_override["compact_target"] = compact_target
    if context_override:
        cli_overrides["context"] = context_override

    budget_override: dict[str, Any] = {}
    if max_turns is not None:
        budget_override["max_turns"] = max_turns
    if max_tool_calls is not None:
        budget_override["max_tool_calls"] = max_tool_calls
    if max_duration is not None:
        budget_override["max_duration_seconds"] = max_duration
    if max_total_tokens is not None:
        budget_override["max_total_tokens"] = max_total_tokens
    if budget_override:
        cli_overrides["budget"] = budget_override

    if permission_mode is not None:
        cli_overrides["permissions"] = {"mode": permission_mode}

    logging_override: dict[str, Any] = {}
    if log_level is not None:
        logging_override["level"] = log_level
    if log_file is not None:
        logging_override["file"] = str(log_file)
    if logging_override:
        cli_overrides["logging"] = logging_override

    try:
        loaded = load_config(
            workspace=workspace_path,
            user_config_path=config.expanduser() if config is not None else None,
            env=os.environ,
            cli_overrides=cli_overrides,
        )
    except (ValueError, OSError, ValidationError) as exc:
        renderer.render_error(f"Configuration error: {exc}")
        raise typer.Exit(code=EXIT_ERROR) from exc

    cfg = loaded.config
    mode = cfg.permissions.mode
    tool_overrides = dict(cfg.permissions.tool_overrides)
    resolved_system = cfg.defaults.system
    resolved_context_window = cfg.context.context_window
    resolved_compact_threshold = cfg.context.compact_threshold
    resolved_compact_target = cfg.context.compact_target
    resolved_max_output_tokens = cfg.context.max_output_tokens

    sessions_dir = Path(cfg.sessions.dir) if cfg.sessions.dir else None
    all_secrets = tuple(
        dict.fromkeys(
            s
            for s in (
                *(os.environ.get(name, "").strip() for name in _API_KEY_ENV.values()),
                *auth_store.all_secrets(),
            )
            if s
        )
    )
    store = JsonlSessionStore.for_workspace(
        workspace_path,
        secrets=all_secrets,
        base_dir=sessions_dir,
    )
    # Support piped stdin as automatic headless mode when -p is omitted.
    headless_prompt = prompt
    if headless_prompt is None and not sys.stdin.isatty():
        piped = sys.stdin.read().strip()
        if piped:
            headless_prompt = piped
    is_interactive = headless_prompt is None

    try:
        if continue_session and session is not None:
            raise SessionError("Choose either --continue or --session.")
        if session is not None and not session.strip():
            raise SessionError("A session ID is required.")
        tree = (
            select(store, session or "")
            if continue_session or session is not None
            else None
        )
        conversation = Conversation(store, workspace_path, tree)
        state = tree.resume() if tree else AgentState()
    except (ValueError, OSError) as exc:
        renderer.render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR) from exc

    saved = conversation.model
    effective_model = model
    effective_provider = provider
    if saved and not effective_model:
        effective_model = saved.model
        effective_provider = effective_provider or saved.provider
    elif (
        saved
        and effective_model
        and not effective_provider
        and "/" not in effective_model
    ):
        effective_provider = saved.provider
    if effective_model is None:
        effective_model = cfg.defaults.model
    if effective_provider is None:
        effective_provider = cfg.defaults.provider

    if provider is not None and provider.strip().lower() not in _API_KEY_ENV:
        supported = ", ".join(sorted(_API_KEY_ENV))
        renderer.render_error(
            f"Unknown provider {provider.strip().lower()!r}. Supported providers: {supported}"
        )
        raise typer.Exit(code=EXIT_ERROR)

    provider_name = ""
    model_id = ""
    api_key = ""
    model_provider: Any = None
    initial_setup: Literal["connect", "model"] | None = None

    registry = create_default_registry()
    try:
        provider_name, model_id, api_key = resolve_provider_and_model(
            model_arg=effective_model,
            provider_arg=effective_provider,
            env=os.environ,
            auth_store=auth_store,
        )
        model_provider = registry.create(
            _provider_config(
                provider_name,
                api_key,
                os.environ,
                timeout=request_timeout,
                endpoint=cfg.providers.get(provider_name),
                default_timeout=cfg.defaults.request_timeout,
            )
        )
    except ValueError as exc:
        if not is_interactive:
            renderer.render_error(str(exc))
            raise typer.Exit(code=EXIT_ERROR) from exc
        provider_name = ""
        model_id = ""
        api_key = ""
        model_provider = None
        has_keyed_provider = any(
            bool(resolve_api_key(name, env=os.environ, auth_store=auth_store)[0])
            for name in _API_KEY_ENV
            if name not in _KEYLESS_PROVIDERS
        )
        requested_prov = (effective_provider or "").strip().lower()
        requested_ready = bool(
            requested_prov in _API_KEY_ENV
            and (
                requested_prov in _KEYLESS_PROVIDERS
                or resolve_api_key(requested_prov, env=os.environ, auth_store=auth_store)[0]
            )
        )
        initial_setup = (
            "model" if (has_keyed_provider or requested_ready) else "connect"
        )

    try:
        runtime = LocalRuntime(
            workspace_path, allow_outside_workspace=allow_outside_workspace
        )
        instructions = project_instructions(workspace_path)
    except (ValueError, OSError) as exc:
        renderer.render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR) from exc

    tools = register_builtin_tools(
        ToolRegistry(),
        runtime,
        max_output_chars=cfg.budget.max_tool_output_chars,
        spill_dir=Path(tempfile.gettempdir()) / "rath-spill",
        on_todos_update=lambda items: setattr(state, "todos", items),
    )

    hooks = HookRegistry()
    extra_skill_dirs = (skills_dir.expanduser(),) if skills_dir is not None else ()
    skill_registry = SkillRegistry.discover(
        workspace=workspace_path,
        extra_dirs=extra_skill_dirs,
        env=os.environ,
    )
    extension_manager = ExtensionManager()
    if cfg.extensions.enabled:
        ext_ctx = ExtensionContext(
            tools=tools,
            hooks=hooks,
            skills=skill_registry,
            config=cfg,
        )
        try:
            extension_manager.load_enabled_extensions(
                cfg.extensions.enabled,
                ext_ctx,
                trusted=True,
            )
        except (ExtensionTrustError, ImportError, ValueError, TypeError) as exc:
            renderer.render_error(f"Extension error: {exc}")
            raise typer.Exit(code=EXIT_ERROR) from exc

    if len(skill_registry) > 0:
        tools.register(make_load_skill_tool(skill_registry), overwrite=True)

    initial_active_skills: dict[str, LoadedSkill] = {}
    for requested_skill in skill or ():
        try:
            loaded_skill = skill_registry.load(requested_skill)
        except (KeyError, ValueError, OSError) as exc:
            renderer.render_error(str(exc))
            raise typer.Exit(code=EXIT_ERROR) from exc
        initial_active_skills[loaded_skill.metadata.name.lower()] = loaded_skill

    mcp_manager = McpManager()

    # Configure structured logging: NEVER write to stderr in interactive TUI mode.
    configure_logging(
        level=cfg.logging.level,
        log_file=cfg.logging.file,
        stderr=cfg.logging.stderr and headless_prompt is not None,
        secrets=store.secrets,
    )

    if headless_prompt is not None:
        assert model_provider is not None
        for warning in loaded.warnings:
            renderer.err_console.print(Text(f"  warning: {warning}", style="status.warn"))

        async def _run_once() -> int:
            try:
                if cfg.mcp_servers:
                    infos = await mcp_manager.connect_all(
                        cfg.mcp_servers,
                        tools,
                        default_cwd=workspace_path,
                    )
                    for info in infos:
                        if info.error:
                            renderer.err_console.print(
                                Text(
                                    f"  warning: MCP server '{info.name}' failed: {info.error}",
                                    style="status.warn",
                                )
                            )
                policy = PermissionPolicy(
                    mode=mode,
                    tool_overrides=tool_overrides,
                    approval_handler=None,
                )
                agent = Agent(
                    provider=model_provider,
                    config=AgentConfig(
                        model=model_id,
                        system=build_session_system_prompt(
                            workspace_path, resolved_system
                        ),
                        project_instructions=instructions,
                        skill_instructions=tuple(
                            s.render_prompt_block()
                            for s in initial_active_skills.values()
                        ),
                        context_window=resolved_context_window,
                        model_windows=dict(cfg.context.model_windows),
                        compact_threshold=resolved_compact_threshold,
                        compact_target=resolved_compact_target,
                        compact_mode=cfg.context.compact_mode,
                        max_tokens=resolved_max_output_tokens,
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
                    ),
                    tools=tools,
                    permission_policy=policy,
                    hooks=hooks,
                )
                conversation.prepare(state, provider_name, model_id)
                async with model_provider:
                    if resolved_context_window is None and isinstance(
                        model_provider, ContextWindowProbe
                    ):
                        await model_provider.probe_context_window(model_id)
                    return await run_headless(
                        agent,
                        headless_prompt,
                        state=state,
                        conversation=conversation,
                        output_format=output_fmt,
                    )
            finally:
                await mcp_manager.aclose()
                await extension_manager.aclose()

        try:
            code = asyncio.run(_run_once())
        except (SessionError, OSError) as exc:
            renderer.render_error(f"Session error: {exc}")
            code = EXIT_ERROR
        except KeyboardInterrupt:
            code = EXIT_CANCELLED
        raise typer.Exit(code=code)

    provider_endpoints = dict(cfg.providers)

    def _build_provider_factory(
        prov_name: str, prov_key: str, endpoint: ProviderEndpointConfig | None = None
    ) -> partial[Any]:
        return partial(
            registry.create,
            _provider_config(
                prov_name,
                prov_key,
                os.environ,
                timeout=request_timeout,
                endpoint=endpoint or provider_endpoints.get(prov_name),
                default_timeout=cfg.defaults.request_timeout,
            ),
        )

    factories = {}
    for name in _API_KEY_ENV:
        if name == "opencode_zen_free" and name != provider_name:
            continue
        key, _ = resolve_api_key(name, env=os.environ, auth_store=auth_store)
        if key or name in _KEYLESS_PROVIDERS:
            factories[name] = _build_provider_factory(name, key)
    tui = HarnessTUI(
        provider_factories=factories,
        provider_factory_builder=_build_provider_factory,
        setup_endpoint_factory_builder=_build_provider_factory,
        provider_endpoints=provider_endpoints,
        user_config_path=user_config_path,
        auth_store=auth_store,
        request_timeout=request_timeout if request_timeout is not None else cfg.defaults.request_timeout,
        log_level=cfg.logging.level,
        log_file=cfg.logging.file,
        project=instructions,
        context_window=resolved_context_window,
        model_windows=cfg.context.model_windows,
        compact_threshold=resolved_compact_threshold,
        compact_target=resolved_compact_target,
        compact_mode=cfg.context.compact_mode,
        max_output_tokens=resolved_max_output_tokens,
        max_provider_retries=cfg.retry.max_retries,
        retry_base_delay=cfg.retry.base_delay,
        max_retry_delay_seconds=cfg.retry.max_delay,
        retry_jitter=cfg.retry.jitter,
        startup_warnings=loaded.warnings,
        hooks=hooks,
        skills=skill_registry,
        active_skills=initial_active_skills,
        user_skills_dir=default_user_skills_dir(os.environ),
        extra_skill_dirs=extra_skill_dirs,
        mcp_manager=mcp_manager,
        mcp_servers=cfg.mcp_servers,
        conversation=conversation,
        state=state,
        history_secrets=store.secrets,
        provider=model_provider,
        provider_name=provider_name,
        model_id=model_id,
        initial_setup=initial_setup,
        persist_model_selection=True,
        runtime=runtime,
        tools=tools,
        permission_mode=mode,
        tool_overrides=tool_overrides,
        system=resolved_system,
        max_turns=cfg.budget.max_turns,
        max_tool_calls=cfg.budget.max_tool_calls,
        max_duration_seconds=cfg.budget.max_duration_seconds,
        max_total_tokens=cfg.budget.max_total_tokens,
        max_tool_output_chars=cfg.budget.max_tool_output_chars,
    )
    tui.bind_interactive_tools()

    async def _run_tui() -> int:
        try:
            if cfg.mcp_servers:
                infos = await mcp_manager.connect_all(
                    cfg.mcp_servers,
                    tools,
                    default_cwd=workspace_path,
                )
                for info in infos:
                    if info.error:
                        tui._append_info(
                            f"warning: MCP server '{info.name}' failed: {info.error}"
                        )
                tui._refresh_context_usage()
            return await tui.run()
        finally:
            await mcp_manager.aclose()
            await extension_manager.aclose()

    try:
        code = asyncio.run(_run_tui())
    except KeyboardInterrupt:
        code = EXIT_CANCELLED
    raise typer.Exit(code=code)


def main() -> None:
    app()
