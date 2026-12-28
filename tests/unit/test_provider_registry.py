import httpx
import pytest
from pydantic import SecretStr, ValidationError

from rath_cli.agent import AgentConfig
from rath_cli.context import ContextBuilder
from rath_cli.provider import (
    DEFAULT_LLAMA_CPP_BASE_URL,
    DEFAULT_LLAMA_CPP_TIMEOUT,
    AnthropicProvider,
    LlamaCppProvider,
    MetadataProvider,
    ModelProvider,
    OpenAICompatibleProvider,
    ProviderConfig,
    ProviderRegistry,
    create_default_registry,
    llama_cpp_provider,
)
from tests.fixtures.providers import ScriptedProvider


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
        assert isinstance(provider, LlamaCppProvider)
        assert isinstance(provider, MetadataProvider)
        assert str(provider._client.base_url).rstrip("/") == "https://example.test/v1"
        assert provider._client.headers["authorization"] == "Bearer server-secret"
        assert provider._client.timeout == httpx.Timeout(DEFAULT_LLAMA_CPP_TIMEOUT)


async def test_llama_cpp_provider_adds_ngrok_header_and_probes_live_context_window() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        assert request.headers.get("ngrok-skip-browser-warning") == "1"
        return httpx.Response(
            200,
            json={"default_generation_settings": {"n_ctx": 32768}},
        )

    provider = llama_cpp_provider(
        "secret",
        base_url="https://demo.ngrok-free.app/v1",
        transport=httpx.MockTransport(handler),
    )
    async with provider:
        assert provider.metadata("qwen4-35b-l4").context_window is None
        detected = await provider.probe_context_window()
        assert detected == 32768
        assert seen_urls == ["https://demo.ngrok-free.app/props"]
        builder = ContextBuilder.create(
            AgentConfig(model="qwen4-35b-l4"), provider, []
        )
        assert builder.window == 32768
        assert builder.reserve == 8192
        assert builder.budget == 24576


async def test_llama_cpp_provider_falls_back_to_router_models_ctx_size() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/props":
            return httpx.Response(
                200,
                json={"role": "router", "default_generation_settings": {"n_ctx": 0}},
            )
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL",
                            "status": {
                                "value": "loaded",
                                "args": ["--ctx-size", "65536"],
                            },
                        }
                    ]
                },
            )
        return httpx.Response(404)

    provider = llama_cpp_provider(
        "secret",
        base_url="https://demo.ngrok-free.dev/v1",
        transport=httpx.MockTransport(handler),
    )
    async with provider:
        detected = await provider.probe_context_window(
            "unsloth/Qwen4-35B-A3B-GGUF:UD-Q8_K_XL"
        )
        assert detected == 65536
