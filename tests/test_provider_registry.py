import pytest
from pydantic import SecretStr, ValidationError

from harness.provider import (
    DEFAULT_LLAMA_CPP_BASE_URL,
    AnthropicProvider,
    ModelProvider,
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderRegistry,
    create_default_registry,
)
from tests.providers import ScriptedProvider


def test_provider_config_normalizes_name_and_masks_secret() -> None:
    cfg = ProviderConfig(provider="  OpenAI  ", api_key=SecretStr("sk-secret-123"))
    assert cfg.provider == "openai"
    assert "sk-secret-123" not in repr(cfg)
    assert cfg.api_key is not None
    assert cfg.api_key.get_secret_value() == "sk-secret-123"


def test_provider_config_validation_errors() -> None:
    with pytest.raises(ValidationError):
        ProviderConfig(provider="   ")

    with pytest.raises(ValidationError):
        ProviderConfig(provider="openai", timeout=0)

    cfg = ProviderConfig(provider="openai")
    pytest.raises(ValidationError, setattr, cfg, "provider", "anthropic")


def test_registry_register_contains_list_and_create() -> None:
    registry = ProviderRegistry()
    registry.register("  Custom ", lambda cfg: ScriptedProvider(name=cfg.provider))

    assert "custom" in registry
    assert "CUSTOM" in registry
    assert "   " not in registry
    assert "missing" not in registry
    assert registry.list_providers() == ["custom"]

    provider = registry.create(ProviderConfig(provider="CUSTOM"))
    assert isinstance(provider, ModelProvider)
    assert provider.name == "custom"


def test_registry_duplicate_and_overwrite() -> None:
    registry = ProviderRegistry()
    registry.register("fake", lambda _: ScriptedProvider(name="v1"))

    with pytest.raises(ValueError, match="already registered"):
        registry.register("FAKE", lambda _: ScriptedProvider(name="v2"))

    registry.register("FAKE", lambda _: ScriptedProvider(name="v2"), overwrite=True)
    provider = registry.create(ProviderConfig(provider="fake"))
    assert provider.name == "v2"


def test_registry_unknown_provider_lists_available() -> None:
    registry = create_default_registry()
    with pytest.raises(
        ValueError,
        match="anthropic, llama_cpp, openai, opencode_zen, opencode_zen_free, openrouter",
    ):
        registry.create(ProviderConfig(provider="nonexistent"))


@pytest.mark.parametrize(
    ("provider_name", "expected_cls"),
    [
        ("openai", OpenAICompatibleProvider),
        ("llama_cpp", OpenAICompatibleProvider),
        ("opencode_zen", OpenAICompatibleProvider),
        ("openrouter", OpenAICompatibleProvider),
        ("anthropic", AnthropicProvider),
    ],
)
async def test_default_registry_creates_builtin_providers(
    provider_name: str,
    expected_cls: type[object],
) -> None:
    registry = create_default_registry()
    provider = registry.create(
        ProviderConfig(
            provider=provider_name,
            api_key=SecretStr("sk-test"),
            base_url="https://example.test/v1",
            timeout=15.0,
            extra_headers={"X-Custom": "1"},
        )
    )
    async with provider:
        assert isinstance(provider, expected_cls)
        assert isinstance(provider, ModelProvider)
        assert provider.name == provider_name


@pytest.mark.parametrize("provider_name", ["openai", "openrouter", "anthropic", "opencode_zen"])
def test_default_registry_requires_non_empty_api_key(provider_name: str) -> None:
    registry = create_default_registry()

    with pytest.raises(ValueError, match="requires an api_key"):
        registry.create(ProviderConfig(provider=provider_name))

    with pytest.raises(ValueError, match="non-empty api_key"):
        registry.create(ProviderConfig(provider=provider_name, api_key=SecretStr("  ")))


async def test_llama_cpp_provider_defaults_to_local_server_without_api_key() -> None:
    provider = create_default_registry().create(
        ProviderConfig(provider="llama_cpp")
    )
    async with provider:
        assert isinstance(provider, OpenAICompatibleProvider)
        assert provider.name == "llama_cpp"
        assert str(provider._client.base_url).rstrip("/") == DEFAULT_LLAMA_CPP_BASE_URL
        assert "authorization" not in provider._client.headers


async def test_llama_cpp_provider_accepts_api_key_and_custom_base_url() -> None:
    provider = create_default_registry().create(
        ProviderConfig(
            provider="llama_cpp",
            api_key=SecretStr("server-secret"),
            base_url="https://example.test/v1",
        )
    )
    async with provider:
        assert isinstance(provider, OpenAICompatibleProvider)
        assert str(provider._client.base_url).rstrip("/") == "https://example.test/v1"
        assert provider._client.headers["authorization"] == "Bearer server-secret"
