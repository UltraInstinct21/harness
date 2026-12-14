import asyncio
import os
from contextlib import aclosing
from pathlib import Path
from typing import cast

from dotenv import load_dotenv
from pydantic import SecretStr

from harness.agent import (
    Agent,
    AgentConfig,
    AgentState,
    AgentTextDeltaEvent,
    RunCancelledEvent,
    RunCompletedEvent,
    RunFailedEvent,
    ToolExecutionCompletedEvent,
    ToolExecutionStartedEvent,
)
from harness.permissions import ApprovalOutcome, PermissionMode, PermissionPolicy
from harness.provider import ProviderConfig, create_default_registry
from harness.runtime import LocalRuntime
from harness.tools import ToolRegistry, register_builtin_tools
from harness.types import ToolCallBlock

_API_KEY_ENV = {
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}
_VALID_MODES: frozenset[str] = frozenset(
    {"read_only", "ask", "workspace", "unrestricted"}
)


def _prompt_approval(call: ToolCallBlock) -> ApprovalOutcome:
    """Interactive terminal approval prompt for guarded tool calls."""
    print(f"\n[Approval required] {call.name}({call.arguments})")
    try:
        answer = input("Allow? [y]es once / [s]ession / [n]o: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        return "deny"
    if answer in ("y", "yes"):
        return "allow_once"
    if answer in ("s", "session"):
        return "allow_session"
    return "deny"


async def _run() -> None:
    load_dotenv()

    provider_name = os.environ.get("PROVIDER", "openrouter").strip().lower()
    api_key_env = _API_KEY_ENV.get(provider_name, "OPENROUTER_API_KEY")

    try:
        api_key = os.environ[api_key_env]
        model_id = os.environ["MODEL_ID"]
    except KeyError as e:
        print(
            f"Environment variable {e} not found. Please set it in your .env file."
        )
        return

    raw_mode = os.environ.get("PERMISSION_MODE", "workspace").strip().lower()
    if raw_mode not in _VALID_MODES:
        print(
            f"Invalid PERMISSION_MODE {raw_mode!r}. "
            f"Choose from: {', '.join(sorted(_VALID_MODES))}"
        )
        return
    mode = cast(PermissionMode, raw_mode)

    registry = create_default_registry()
    try:
        provider = registry.create(
            ProviderConfig(provider=provider_name, api_key=SecretStr(api_key))
        )
    except ValueError as e:
        print(f"Configuration error: {e}")
        return

    runtime = LocalRuntime(Path.cwd())
    tools = register_builtin_tools(ToolRegistry(), runtime)
    policy = PermissionPolicy(mode=mode, approval_handler=_prompt_approval)

    agent = Agent(
        provider=provider,
        config=AgentConfig(model=model_id),
        tools=tools,
        permission_policy=policy,
    )
    state = AgentState()

    async with provider:
        print(
            f"Connected to {provider.name} ({model_id}) | "
            f"workspace={runtime.workspace_root} | mode={policy.mode}\n"
            "Type your prompt and press Enter. Type 'exit' to quit."
        )

        while True:
            try:
                prompt = input("\nEnter your prompt (or 'exit' to quit): ")
            except (KeyboardInterrupt, EOFError):
                print("\nExiting.")
                break
            if prompt.lower() == "exit":
                break
            if not prompt.strip():
                continue

            printed_header = False
            try:
                async with aclosing(agent.run(prompt, state=state)) as events:
                    async for event in events:
                        match event:
                            case AgentTextDeltaEvent(text=text):
                                if not printed_header:
                                    print("\nModel response: ", end="", flush=True)
                                    printed_header = True
                                print(text, end="", flush=True)
                            case ToolExecutionStartedEvent(tool_call=call):
                                if printed_header:
                                    print()
                                    printed_header = False
                                print(f"\n[Tool] {call.name}({call.arguments})")
                            case ToolExecutionCompletedEvent(
                                tool_name=name, result=res
                            ):
                                status = "error" if res.is_error else "ok"
                                print(f"[Tool {name}: {status}]")
                            case RunCompletedEvent(stop_reason=reason):
                                if printed_header:
                                    print()
                                if reason != "completed":
                                    print(f"\n[Stopped: {reason}]")
                            case RunFailedEvent(error=err):
                                print(f"\nRun failed: {err}")
                            case RunCancelledEvent():
                                print("\n[Run cancelled]")
            except asyncio.CancelledError:
                print("\n[Cancelled]")
                raise


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
