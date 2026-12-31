"""Unit tests for dynamic context-window discovery (provider /models, models.dev, error learning)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from types import TracebackType
from typing import Self

import httpx
import pytest

from rath_cli.agent import AgentConfig, AgentState
from rath_cli.cli.tui import HarnessTUI
from rath_cli.context import ContextBuilder
from rath_cli.provider.anthropic import AnthropicProvider
from rath_cli.provider.catalog import (
    extract_context_window_from_models_payload,
    extract_models_dev_index,
    fetch_models_dev_context_window,
    lookup_in_models_dev_index,
    parse_context_window_from_error,
)
from rath_cli.provider.llama_cpp import LlamaCppProvider
from rath_cli.provider.openai import OpenAICompatibleProvider
from rath_cli.runtime import LocalRuntime
from rath_cli.tools.registry import ToolRegistry
from rath_cli.types import ModelMetadata, ModelRequest, StreamEvent


async def test_live_model_catalogs_use_provider_endpoints_and_filter_ids() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "localhost":
            assert request.url.path == "/v1/models"
            return httpx.Response(200, json={"data": [{"id": "local-alias"}]})
        if request.url.host == "api.anthropic.com":
            assert request.url.path == "/v1/models"
            assert request.headers["x-api-key"] == "test-key"
            assert request.headers["anthropic-version"]
            return httpx.Response(200, json={"data": [{"id": "claude-live"}]})
        if request.url.host == "opencode.ai":
            assert request.url.path == "/zen/v1/models"
            zero_cost = {"text": {"input": {"price": 0}, "output": {"price": 0}}}
            paid_cost = {"text": {"input": {"price": 0}, "output": {"price": 2}}}
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "new-model", "type": "chat", "cost": zero_cost},
                        {"id": "example-free", "type": "chat", "cost": zero_cost},
                        {"id": "paid-free", "type": "chat", "cost": paid_cost},
                        {"id": "unknown-free", "type": "chat"},
                        {"id": "decision-free", "type": "decision", "cost": zero_cost},
                    ]
                },
            )
        assert request.url.path == "/custom/v1/models"
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "org/live-chat"},
                    {"id": "org/live-chat"},
                    {"id": None},
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    async with LlamaCppProvider(
        base_url="http://localhost:8080", transport=transport
    ) as local:
        assert await local.list_models() == ("local-alias",)
    async with AnthropicProvider("test-key", transport=transport) as anthropic:
        assert await anthropic.list_models() == ("claude-live",)
    async with OpenAICompatibleProvider(
        "test-key", base_url="https://provider.example/custom/v1", transport=transport
    ) as custom:
        assert await custom.list_models() == ("org/live-chat",)
    async with OpenAICompatibleProvider(
        "",
        base_url="https://opencode.ai/inference/openai/v1",
        free_model_shaping=True,
        transport=transport,
    ) as zen:
        assert await zen.list_models() == ("new-model", "example-free")
    async with OpenAICompatibleProvider(
        "test-console-key",
        base_url="https://opencode.ai/inference/openai/v1",
        provider_name="opencode_zen",
        transport=transport,
    ) as zen:
        assert await zen.list_models() == (
            "new-model",
            "example-free",
            "paid-free",
            "unknown-free",
        )


@pytest.mark.parametrize(
    ("payload", "model", "expected"),
    [
        # OpenRouter top-level context_length
        (
            {
                "data": [
                    {"id": "anthropic/claude-sonnet-4", "context_length": 200_000},
                    {"id": "qwen/qwen3-coder", "context_length": 262_144},
                ]
            },
            "qwen/qwen3-coder",
            262_144,
        ),
        # OpenRouter nested top_provider.context_length
        (
            {
                "data": [
                    {
                        "id": "acme/new-model",
                        "top_provider": {"context_length": 131_072},
                    }
                ]
            },
            "acme/new-model",
            131_072,
        ),
        # vLLM / SGLang max_model_len
        (
            {"data": [{"id": "Qwen/Qwen3-32B", "max_model_len": 40_960}]},
            "Qwen/Qwen3-32B",
            40_960,
        ),
        # OpenCode limit.context + bare slug matching vendor-prefixed entry
        (
            {"data": [{"id": "acme/big-new-model", "limit": {"context": 512_000}}]},
            "big-new-model",
            512_000,
        ),
        # Vendor-prefixed request matching bare entry id
        (
            {"data": [{"id": "claude-sonnet-4", "context_length": 200_000}]},
            "anthropic/claude-sonnet-4",
            200_000,
        ),
        # Non-matching vendor with same trailing slug does not leak another model's window
        (
            {"data": [{"id": "other/model", "context_length": 128_000}]},
            "missing/model",
            None,
        ),
        # Non-dict / empty payloads
        ({"data": []}, "any", None),
        ("not-a-dict", "any", None),
    ],
)
def test_extract_context_window_from_models_payload(
    payload: object, model: str, expected: int | None
) -> None:
    assert extract_context_window_from_models_payload(payload, model) == expected


def test_models_dev_index_extract_and_lookup() -> None:
    raw = {
        "openai": {
            "models": {
                "gpt-6": {"id": "gpt-6", "limit": {"context": 400_000, "output": 32_768}},
            }
        },
        "anthropic": {
            "models": {
                "claude-opus-5": {
                    "id": "claude-opus-5",
                    "limit": {"context": 1_000_000, "output": 64_000},
                }
            }
        },
        "opencode": {
            "models": {
                "big-pickle": {"id": "big-pickle", "limit": {"context": 200_000}},
            }
        },
    }
    index = extract_models_dev_index(raw)
    assert lookup_in_models_dev_index(index, "openai", "gpt-6") == 400_000
    assert lookup_in_models_dev_index(index, "anthropic", "claude-opus-5") == 1_000_000
    assert lookup_in_models_dev_index(index, "opencode_zen", "big-pickle") == 200_000
    assert (
        lookup_in_models_dev_index(index, "opencode_zen_free", "big-pickle") == 200_000
    )
    # Cross-provider fallback for custom gateway / OpenRouter slugs
    assert (
        lookup_in_models_dev_index(index, "openrouter", "anthropic/claude-opus-5")
        == 1_000_000
    )
    assert lookup_in_models_dev_index(index, "openai", "does-not-exist") is None


async def test_fetch_models_dev_context_window_caches_and_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RATH_DISABLE_MODELS_DEV", raising=False)
    cache_path = tmp_path / "models_dev_context.json"
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "openai": {
                    "models": {
                        "gpt-99": {"id": "gpt-99", "limit": {"context": 500_000}},
                    }
                }
            },
        )

    transport = httpx.MockTransport(handler)
    first = await fetch_models_dev_context_window(
        "openai", "gpt-99", cache_path=cache_path, transport=transport
    )
    assert first == 500_000
    assert calls == 1
    assert cache_path.is_file()

    # Second call within TTL reads from disk cache without hitting transport.
    second = await fetch_models_dev_context_window(
        "openai", "gpt-99", cache_path=cache_path, transport=transport
    )
    assert second == 500_000
    assert calls == 1

    # Expired TTL + failing network falls back silently to stale cache.
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    stale = await fetch_models_dev_context_window(
        "openai",
        "gpt-99",
        cache_path=cache_path,
        ttl_seconds=0.0,
        transport=httpx.MockTransport(failing_handler),
    )
    assert stale == 500_000


async def test_fetch_models_dev_respects_disable_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RATH_DISABLE_MODELS_DEV", "1")
    cache_path = tmp_path / "models_dev_context.json"
    # Pre-seed stale cache; with disable env set, no network call happens and cache still works.
    cache_path.write_text(
        json.dumps(
            {"fetched_at": 0.0, "providers": {"openai": {"gpt-cached": 128_000}}}
        ),
        encoding="utf-8",
    )
    result = await fetch_models_dev_context_window(
        "openai", "gpt-cached", cache_path=cache_path, ttl_seconds=60.0
    )
    assert result == 128_000


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "request (68263 tokens) exceeds the available context size (65536 tokens)",
            65_536,
        ),
        (
            "This model's maximum context length is 128000 tokens. However, your messages resulted in 140000 tokens.",
            128_000,
        ),
        (
            "prompt is too long: 210000 tokens > 200000 maximum",
            200_000,
        ),
        (
            "Input exceeds context window: 1,048,576 tokens",
            1_048_576,
        ),
        ("Rate limit exceeded, retry in 5 seconds", None),
        ("", None),
    ],
)
def test_parse_context_window_from_error(message: str, expected: int | None) -> None:
    assert parse_context_window_from_error(message) == expected


async def test_openai_provider_probes_live_models_and_caches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path.endswith("/models")
        return httpx.Response(
            200,
            json={"data": [{"id": "acme/brand-new", "context_length": 300_000}]},
        )

    async def fail_models_dev(*_args: object, **_kwargs: object) -> int | None:
        raise AssertionError("models.dev should not be called when /models succeeds")

    monkeypatch.setattr(
        "rath_cli.provider.openai.fetch_models_dev_context_window", fail_models_dev
    )

    async with OpenAICompatibleProvider(
        "test-key",
        base_url="https://example.test/v1",
        provider_name="openrouter",
        transport=httpx.MockTransport(handler),
    ) as provider:
        assert provider.metadata("acme/brand-new").context_window is None
        window = await provider.probe_context_window("acme/brand-new")
        assert window == 300_000
        assert provider.metadata("acme/brand-new").context_window == 300_000
        # Cached on subsequent calls
        assert await provider.probe_context_window("acme/brand-new") == 300_000
        assert calls == 1


async def test_openai_provider_falls_back_to_models_dev_when_models_lacks_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # Standard OpenAI /v1/models does not return context_length
        return httpx.Response(200, json={"data": [{"id": "gpt-future"}]})

    async def fake_models_dev(
        provider_name: str, model_id: str, **_kwargs: object
    ) -> int | None:
        assert provider_name == "openai"
        assert model_id == "gpt-future"
        return 400_000

    monkeypatch.setattr(
        "rath_cli.provider.openai.fetch_models_dev_context_window", fake_models_dev
    )

    async with OpenAICompatibleProvider(
        "test-key",
        base_url="https://api.openai.com/v1",
        provider_name="openai",
        transport=httpx.MockTransport(handler),
    ) as provider:
        window = await provider.probe_context_window("gpt-future")
        assert window == 400_000
        assert provider.metadata("gpt-future").context_window == 400_000


async def test_anthropic_provider_probes_models_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_models_dev(
        provider_name: str, model_id: str, **_kwargs: object
    ) -> int | None:
        assert provider_name == "anthropic"
        assert model_id == "claude-future-5"
        return 1_000_000

    monkeypatch.setattr(
        "rath_cli.provider.anthropic.fetch_models_dev_context_window", fake_models_dev
    )

    async with AnthropicProvider("test-key") as provider:
        assert provider.metadata("claude-future-5").context_window is None
        window = await provider.probe_context_window("claude-future-5")
        assert window == 1_000_000
        assert provider.metadata("claude-future-5").context_window == 1_000_000


def test_context_builder_applies_learned_window_precedence() -> None:
    # Unknown model adopts learned_window
    b_unknown = ContextBuilder.create(
        AgentConfig(model="acme/unlisted"), None, [], learned_window=65_536
    )
    assert b_unknown.window == 65_536

    # Known model (qwen4 = 262_144) shrinks if server enforces a stricter learned_window
    b_stricter = ContextBuilder.create(
        AgentConfig(model="qwen4"), None, [], learned_window=32_768
    )
    assert b_stricter.window == 32_768

    # Explicit user context_window always wins
    b_explicit = ContextBuilder.create(
        AgentConfig(model="acme/unlisted", context_window=100_000),
        None,
        [],
        learned_window=32_768,
    )
    assert b_explicit.window == 100_000


async def test_tui_model_switch_resets_learned_window_and_probes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    class ProbingProvider:
        name = "custom"

        def __init__(self) -> None:
            self.probed: list[str] = []
            self.windows: dict[str, int] = {}

        def metadata(self, model: str) -> ModelMetadata:
            return ModelMetadata(
                model=model,
                provider=self.name,
                context_window=self.windows.get(model),
            )

        async def probe_context_window(self, model: str) -> int | None:
            self.probed.append(model)
            self.windows[model] = 192_000
            return 192_000

        async def stream(
            self, request: ModelRequest
        ) -> AsyncGenerator[StreamEvent]:
            if False:
                yield  # pragma: no cover

        async def aclose(self) -> None:
            return None

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: TracebackType | None,
        ) -> None:
            await self.aclose()

    provider = ProbingProvider()
    state = AgentState(learned_context_window=65_536)
    tui = HarnessTUI(
        provider=provider,
        provider_name="custom",
        model_id="acme/old-model",
        runtime=LocalRuntime(tmp_path),
        tools=ToolRegistry(),
        permission_mode="read_only",
        state=state,
    )
    assert tui._context_builder().window == 65_536

    tui._apply_model_selection("custom", "acme/new-model")
    assert state.learned_context_window is None
    assert tui._probe_task is not None
    await asyncio.wait_for(tui._probe_task, timeout=2.0)

    assert provider.probed == ["acme/new-model"]
    assert tui._context_builder().window == 192_000
    tui.close()
