import inspect
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self

import pytest

from harness.provider.base import MetadataProvider, ModelProvider
from harness.types import (
    Message,
    ModelMetadata,
    ModelRequest,
    StreamEvent,
    TextDeltaEvent,
)


class FakeProvider:
    """Minimal structural provider: no inheritance from ModelProvider."""

    def __init__(self) -> None:
        self.closed = False

    @property
    def name(self) -> str:
        return "fake"

    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
        yield TextDeltaEvent(text=f"hello from {request.model}")

    async def aclose(self) -> None:
        self.closed = True

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()


class AttributeNameProvider(FakeProvider):
    """``name`` as a plain attribute instead of a property."""

    name = "attr-fake"


class MetadataFakeProvider(FakeProvider):
    def metadata(self, model: str) -> ModelMetadata:
        return ModelMetadata(
            provider=self.name, model=model, supports_tools=True, context_window=128_000
        )


def test_fake_provider_satisfies_protocol_structurally() -> None:
    provider = FakeProvider()

    assert isinstance(provider, ModelProvider)
    assert provider.name == "fake"


def test_attribute_name_provider_satisfies_protocol() -> None:
    provider = AttributeNameProvider()

    assert isinstance(provider, ModelProvider)
    assert provider.name == "attr-fake"


def test_missing_member_does_not_satisfy_protocol() -> None:
    class MissingClose:
        name = "incomplete"

        async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
            yield TextDeltaEvent(text="hi")

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: TracebackType | None,
        ) -> None: ...

    class MissingName:
        async def stream(self, request: ModelRequest) -> AsyncIterator[StreamEvent]:
            yield TextDeltaEvent(text="hi")

        async def aclose(self) -> None: ...

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: TracebackType | None,
        ) -> None: ...

    assert not isinstance(MissingClose(), ModelProvider)
    assert not isinstance(MissingName(), ModelProvider)
    assert not isinstance(object(), ModelProvider)


def test_stream_is_plain_def_returning_async_iterator() -> None:
    # Async-generator implementations are plain `def` at the protocol level;
    # `async def stream(...) -> AsyncIterator[T]` would be a coroutine.
    assert not inspect.iscoroutinefunction(ModelProvider.stream)
    assert not inspect.isasyncgenfunction(ModelProvider.stream)
    assert inspect.iscoroutinefunction(ModelProvider.aclose)
    assert inspect.iscoroutinefunction(ModelProvider.__aenter__)
    assert inspect.iscoroutinefunction(ModelProvider.__aexit__)


async def test_stream_yields_events() -> None:
    provider = FakeProvider()
    request = ModelRequest(model="fake-1", messages=[Message.user("hi")])

    events = [event async for event in provider.stream(request)]

    assert events == [TextDeltaEvent(text="hello from fake-1")]


async def test_async_context_manager_closes_provider() -> None:
    provider = FakeProvider()

    async with provider as entered:
        assert entered is provider
        assert provider.closed is False

    assert provider.closed is True


async def test_async_context_manager_closes_on_exception() -> None:
    provider = FakeProvider()

    with pytest.raises(RuntimeError, match="boom"):
        async with provider:
            raise RuntimeError("boom")

    assert provider.closed is True


def test_metadata_provider_is_optional() -> None:
    plain = FakeProvider()
    with_metadata = MetadataFakeProvider()

    assert isinstance(plain, ModelProvider)
    assert not isinstance(plain, MetadataProvider)

    assert isinstance(with_metadata, ModelProvider)
    assert isinstance(with_metadata, MetadataProvider)

    metadata = with_metadata.metadata("fake-1")
    assert metadata == ModelMetadata(
        provider="fake",
        model="fake-1",
        supports_tools=True,
        context_window=128_000,
    )


def test_model_provider_cannot_be_instantiated() -> None:
    with pytest.raises(TypeError):
        ModelProvider()  # type: ignore[abstract]
