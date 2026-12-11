import asyncio
import os
from contextlib import aclosing

from dotenv import load_dotenv
from pydantic import SecretStr

from harness.provider import (
    ProviderConfig,
    ProviderError,
    create_default_registry,
)
from harness.types import (
    Message,
    MessageEndEvent,
    ModelRequest,
    ProviderErrorEvent,
    TextDeltaEvent,
)

_API_KEY_ENV = {
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}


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

    registry = create_default_registry()
    try:
        provider = registry.create(
            ProviderConfig(provider=provider_name, api_key=SecretStr(api_key))
        )
    except ValueError as e:
        print(f"Configuration error: {e}")
        return

    messages: list[Message] = []
    async with provider:
        print(
            f"Connected to {provider.name} ({model_id}). "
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

            messages.append(Message.user(prompt))
            request = ModelRequest(model=model_id, messages=list(messages))
            chunks: list[str] = []
            had_error = False

            try:
                print("\nModel response: ", end="", flush=True)
                async with aclosing(provider.stream(request)) as stream:
                    async for event in stream:
                        match event:
                            case TextDeltaEvent(text=text):
                                chunks.append(text)
                                print(text, end="", flush=True)
                            case ProviderErrorEvent(message=msg, code=code):
                                suffix = f" ({code})" if code else ""
                                print(f"\nProvider error{suffix}: {msg}")
                                had_error = True
                                break
                            case MessageEndEvent():
                                pass
                print()
            except asyncio.CancelledError:
                print("\n[Stream cancelled]")
                if chunks:
                    messages.append(Message.assistant("".join(chunks)))
                else:
                    messages.pop()
                raise
            except ProviderError as e:
                status = f" ({e.status_code})" if e.status_code else ""
                print(f"\nProvider error{status}: {e.message}")
                messages.pop()
            else:
                if had_error:
                    messages.pop()
                else:
                    messages.append(Message.assistant("".join(chunks)))


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
