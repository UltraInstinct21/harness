from collections.abc import Callable
from typing import Any

from pydantic import Field, SecretStr, field_validator

from rath_cli.provider.anthropic import AnthropicProvider
from rath_cli.provider.base import ModelProvider
from rath_cli.provider.llama_cpp import llama_cpp_provider
from rath_cli.provider.openai import OpenAICompatibleProvider, openrouter_provider
from rath_cli.provider.zen import opencode_zen_free_provider, opencode_zen_provider
from rath_cli.types import FrozenModel


def _normalize_name(value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("provider name must not be empty")
        return normalized



class ProviderConfig (FrozenModel):
    provider: str
    api_key: SecretStr | None = None
    base_url: str | None = None
    timeout: float | None = Field(default=None, gt=0)
    extra_headers: dict[str, str] = Field(default_factory=dict)
    
    
    @field_validator("provider")
    @classmethod
    def _validate_provider(cls, value: str) -> str:
        return _normalize_name(value)
    
    
ProviderFactory = Callable[[ProviderConfig], ModelProvider]


class ProviderRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, ProviderFactory] = {}

    def register(
        self,
        name: str,
        factory: ProviderFactory,
        *,
        overwrite: bool = False,
    ) -> None:
        key = _normalize_name(name)
        if key in self._factories and not overwrite:
            raise ValueError(
                f"Provider {key!r} is already registered. "
                "Pass overwrite=True to replace it."
            )
        self._factories[key] = factory

    def create(self, config: ProviderConfig) -> ModelProvider:
        factory = self._factories.get(config.provider)
        if factory is None:
            available = ", ".join(self.list_providers()) or "<none>"
            raise ValueError(
                f"Unknown provider {config.provider!r}. "
                f"Available providers: {available}"
            )
        return factory(config)

    def list_providers(self) -> list[str]:
        return sorted(self._factories.keys())

    def __contains__(self, name: str) -> bool:
        try:
            key = _normalize_name(name)
        except ValueError:
            return False
        return key in self._factories


def _require_api_key(config: ProviderConfig) -> str:
    if config.api_key is None:
        raise ValueError(f"Provider {config.provider!r} requires an api_key.")
    raw = config.api_key.get_secret_value().strip()
    if not raw:
        raise ValueError(
            f"Provider {config.provider!r} requires a non-empty api_key."
        )
    return raw


def _common_kwargs(config: ProviderConfig) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "extra_headers": dict(config.extra_headers) if config.extra_headers else None,
    }
    if config.timeout is not None:
        kwargs["timeout"] = config.timeout
    if config.base_url is not None:
        kwargs["base_url"] = config.base_url
    return kwargs


def _create_openai(config: ProviderConfig) -> ModelProvider:
    api_key = _require_api_key(config)
    return OpenAICompatibleProvider(api_key, **_common_kwargs(config))


def _create_llama_cpp(config: ProviderConfig) -> ModelProvider:
    api_key = config.api_key.get_secret_value().strip() if config.api_key else ""
    return llama_cpp_provider(api_key, **_common_kwargs(config))


def _create_opencode_zen(config: ProviderConfig) -> ModelProvider:
    return opencode_zen_provider(_require_api_key(config), **_common_kwargs(config))


def _create_opencode_zen_free(config: ProviderConfig) -> ModelProvider:
    # Free models need no paid key; an ``st_`` session token or a Console key
    # may be supplied as api_key, and no key at all is also accepted.
    api_key = config.api_key.get_secret_value().strip() if config.api_key else ""
    extra = dict(config.extra_headers or {})
    session_token = extra.pop("x-opencode-session-token", None) or None
    org_id = extra.pop("x-opencode-org-id", None) or None
    kwargs = _common_kwargs(config)
    kwargs["extra_headers"] = extra or None
    return opencode_zen_free_provider(
        api_key, session_token=session_token, org_id=org_id, **kwargs
    )


def _create_openrouter(config: ProviderConfig) -> ModelProvider:
    api_key = _require_api_key(config)
    kwargs = _common_kwargs(config)
    if "base_url" in kwargs or kwargs.get("extra_headers") is not None:
        return OpenAICompatibleProvider(
            api_key,
            base_url=kwargs.pop("base_url", "https://openrouter.ai/api/v1"),
            provider_name="openrouter",
            **kwargs,
        )
    if config.timeout is not None:
        return openrouter_provider(api_key, timeout=config.timeout)
    return openrouter_provider(api_key)


def _create_anthropic(config: ProviderConfig) -> ModelProvider:
    api_key = _require_api_key(config)
    return AnthropicProvider(api_key, **_common_kwargs(config))


def create_default_registry() -> ProviderRegistry:
    registry = ProviderRegistry()
    registry.register("openai", _create_openai)
    registry.register("llama_cpp", _create_llama_cpp)
    registry.register("opencode_zen", _create_opencode_zen)
    registry.register("opencode_zen_free", _create_opencode_zen_free)
    registry.register("openrouter", _create_openrouter)
    registry.register("anthropic", _create_anthropic)
    return registry

