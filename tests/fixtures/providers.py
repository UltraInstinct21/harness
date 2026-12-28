"""Offline provider doubles with the same stream lifecycle as real providers."""

from collections.abc import AsyncGenerator, Sequence
from types import TracebackType
from typing import Self

from rath_cli.types import ModelRequest, StreamEvent


class StubProvider:
    name = "test"

    async def aclose(self) -> None:
        pass

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()


class ScriptedProvider(StubProvider):
    def __init__(
        self,
        turns: Sequence[Sequence[StreamEvent] | Exception] = (),
        *,
        name: str = "scripted",
    ) -> None:
        self.name = name
        self._turns = iter(turns)
        self.requests: list[ModelRequest] = []

    async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        self.requests.append(request)
        step = next(self._turns, None)
        if step is None:
            raise AssertionError("ScriptedProvider ran out of turns")
        if isinstance(step, Exception):
            raise step
        for event in step:
            yield event
