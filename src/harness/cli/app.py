"""Typer CLI entry point dispatching interactive TUI and headless execution."""

import asyncio
import os
import sys
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Annotated, cast

import typer
from dotenv import load_dotenv
from pydantic import SecretStr

from harness.agent import Agent, AgentConfig, AgentState, ExecutionBudget
from harness.cli.commands import VALID_PERMISSION_MODES
from harness.cli.headless import (
    EXIT_CANCELLED,
    EXIT_ERROR,
    OutputFormat,
    run_headless,
)
from harness.cli.render import TerminalRenderer
from harness.cli.sessions import Conversation, select
from harness.cli.tui import HarnessTUI
from harness.context import project_instructions
from harness.permissions import PermissionMode, PermissionPolicy
from harness.provider import ProviderConfig, create_default_registry
from harness.runtime import LocalRuntime
from harness.session import JsonlSessionStore, SessionError
from harness.tools import ToolRegistry, register_builtin_tools

_API_KEY_ENV: dict[str, str] = {
    "openrouter": "OPENROUTER_API_KEY",
    "llama_cpp": "LLAMA_CPP_API_KEY",
    "opencode_zen": "OPENCODE_ZEN_API_KEY",
    "opencode_zen_free": "OPENCODE_ZEN_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}

_BASE_URL_ENV: dict[str, str] = {"llama_cpp": "LLAMA_CPP_BASE_URL"}
_KEYLESS_PROVIDERS = frozenset({"llama_cpp", "opencode_zen_free"})

app = typer.Typer(
    name="harness",
    help="Lightweight, model-agnostic coding agent CLI.",
    add_completion=False,
    no_args_is_help=False,
)


def resolve_provider_and_model(
    *,
    model_arg: str | None,
    provider_arg: str | None,
    env: Mapping[str, str],
) -> tuple[str, str, str]:
    """Resolve ``(provider_name, model_id, api_key)`` from CLI flags and env vars.

    Supports both explicit ``--provider`` and ``--model provider/model`` syntax,
    while preserving OpenRouter model slugs containing ``/`` (e.g.
    ``anthropic/claude-sonnet-4``) when OpenRouter is the active provider.
    """
    raw_model = (model_arg or env.get("MODEL_ID") or "").strip()
    if not raw_model:
        raise ValueError(
            "No model specified. Pass --model <model> or set MODEL_ID in your .env file."
        )

    explicit_provider = (provider_arg or "").strip().lower()
    env_provider = env.get("PROVIDER", "").strip().lower()

    if explicit_provider:
        provider_name = explicit_provider
        model_id = raw_model
    elif "/" in raw_model:
        prefix, rest = raw_model.split("/", 1)
        prefix_lower = prefix.strip().lower()
        if prefix_lower in _API_KEY_ENV and rest.strip():
            if prefix_lower in (
                "openrouter",
                "llama_cpp",
                "opencode_zen",
                "opencode_zen_free",
            ) or (not env_provider and _API_KEY_ENV[prefix_lower] in env):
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

    api_key = env.get(key_var, "").strip()
    if not api_key and provider_name not in _KEYLESS_PROVIDERS:
        raise ValueError(
            f"Environment variable {key_var} is required for provider {provider_name!r}."
        )
    if provider_name == "opencode_zen_free":
        api_key = env.get("OPENCODE_ZEN_SESSION_TOKEN", "").strip() or api_key

    return provider_name, model_id, api_key


def _provider_config(
    provider_name: str, api_key: str, env: Mapping[str, str]
) -> ProviderConfig:
    base_url_env = _BASE_URL_ENV.get(provider_name)
    base_url = env.get(base_url_env, "").strip() if base_url_env else ""
    return ProviderConfig(
        provider=provider_name,
        api_key=SecretStr(api_key),
        base_url=base_url or None,
    )


@app.command()
def cli(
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
            help=(
                "Explicit provider name (openrouter, llama_cpp, opencode_zen, "
                "opencode_zen_free, openai, anthropic)."
            ),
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
    max_output_tokens: Annotated[
        int | None,
        typer.Option(
            "--max-output-tokens", min=1, help="Reserve tokens for each response."
        ),
    ] = None,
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
    """Run Harness interactively or in headless mode (-p / piped stdin)."""
    load_dotenv()
    renderer = TerminalRenderer()

    output_fmt = output.strip().lower()
    if output_fmt not in ("text", "jsonl"):
        renderer.render_error(f"Invalid --output {output!r}. Choose 'text' or 'jsonl'.")
        raise typer.Exit(code=EXIT_ERROR)

    raw_mode = (
        (permission_mode or os.environ.get("PERMISSION_MODE") or "workspace")
        .strip()
        .lower()
    )
    if raw_mode not in VALID_PERMISSION_MODES:
        renderer.render_error(
            f"Invalid permission mode {raw_mode!r}. "
            f"Choose from: {', '.join(sorted(VALID_PERMISSION_MODES))}"
        )
        raise typer.Exit(code=EXIT_ERROR)
    mode = cast(PermissionMode, raw_mode)

    workspace_path = (workspace or Path.cwd()).resolve()
    store = JsonlSessionStore.for_workspace(
        workspace_path,
        secrets=tuple(
            os.environ.get(name, "").strip() for name in _API_KEY_ENV.values()
        ),
    )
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
        saved = conversation.model
        if saved and not model:
            model = saved.model
            provider = provider or saved.provider
        elif saved and model and not provider and "/" not in model:
            provider = saved.provider
        provider_name, model_id, api_key = resolve_provider_and_model(
            model_arg=model,
            provider_arg=provider,
            env=os.environ,
        )
    except (ValueError, OSError) as exc:
        renderer.render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR) from exc

    try:
        runtime = LocalRuntime(workspace_path)
        instructions = project_instructions(workspace_path)
    except (ValueError, OSError) as exc:
        renderer.render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR) from exc

    registry = create_default_registry()
    try:
        model_provider = registry.create(
            _provider_config(provider_name, api_key, os.environ)
        )
    except ValueError as exc:
        renderer.render_error(str(exc))
        raise typer.Exit(code=EXIT_ERROR) from exc

    tools = register_builtin_tools(
        ToolRegistry(),
        runtime,
        on_todos_update=lambda items: setattr(state, "todos", items),
    )

    # Support piped stdin as automatic headless mode when -p is omitted.
    headless_prompt = prompt
    if headless_prompt is None and not sys.stdin.isatty():
        piped = sys.stdin.read().strip()
        if piped:
            headless_prompt = piped

    if headless_prompt is not None:

        async def _run_once() -> int:
            policy = PermissionPolicy(mode=mode, approval_handler=None)
            agent = Agent(
                provider=model_provider,
                config=AgentConfig(
                    model=model_id,
                    system=system,
                    project_instructions=instructions,
                    context_window=context_window,
                    max_tokens=max_output_tokens,
                    budget=ExecutionBudget(
                        max_turns=max_turns,
                        max_tool_calls=max_tool_calls,
                        max_duration_seconds=max_duration,
                        max_total_tokens=max_total_tokens,
                    ),
                ),
                tools=tools,
                permission_policy=policy,
            )
            conversation.prepare(state, provider_name, model_id)
            async with model_provider:
                return await run_headless(
                    agent,
                    headless_prompt,
                    state=state,
                    conversation=conversation,
                    output_format=cast(OutputFormat, output_fmt),
                )

        try:
            code = asyncio.run(_run_once())
        except (SessionError, OSError) as exc:
            renderer.render_error(f"Session error: {exc}")
            code = EXIT_ERROR
        except KeyboardInterrupt:
            code = EXIT_CANCELLED
        raise typer.Exit(code=code)

    factories = {}
    for name, env_name in _API_KEY_ENV.items():
        key = os.environ.get(env_name, "").strip()
        if name == "opencode_zen_free":
            key = os.environ.get("OPENCODE_ZEN_SESSION_TOKEN", "").strip() or key
        if key or name in _KEYLESS_PROVIDERS:
            factories[name] = partial(
                registry.create, _provider_config(name, key, os.environ)
            )
    tui = HarnessTUI(
        provider_factories=factories,
        project=instructions,
        context_window=context_window,
        max_output_tokens=max_output_tokens,
        conversation=conversation,
        state=state,
        history_secrets=store.secrets,
        provider=model_provider,
        provider_name=provider_name,
        model_id=model_id,
        runtime=runtime,
        tools=tools,
        permission_mode=mode,
        system=system,
        max_turns=max_turns,
        max_tool_calls=max_tool_calls,
        max_duration_seconds=max_duration,
        max_total_tokens=max_total_tokens,
    )
    tui.bind_interactive_tools()
    try:
        code = asyncio.run(tui.run())
    except KeyboardInterrupt:
        code = EXIT_CANCELLED
    raise typer.Exit(code=code)


def main() -> None:
    app()
