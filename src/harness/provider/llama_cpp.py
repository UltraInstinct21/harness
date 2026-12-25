from typing import Any

from harness.provider.openai import OpenAICompatibleProvider

DEFAULT_LLAMA_CPP_BASE_URL = "http://127.0.0.1:8000/v1"


def llama_cpp_provider(
    api_key: str = "",
    *,
    base_url: str = DEFAULT_LLAMA_CPP_BASE_URL,
    **kwargs: Any,
) -> OpenAICompatibleProvider:
    """Create an OpenAI-compatible provider for a local llama.cpp server."""
    return OpenAICompatibleProvider(
        api_key,
        base_url=base_url,
        provider_name="llama_cpp",
        **kwargs,
    )
