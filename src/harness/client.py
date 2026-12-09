import json
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self

import httpx


def parse_sse_line(line: str) -> str | None:
    if not line.startswith("data: "):
        return None
    data = line[6:]
    if data == "[DONE]":
        return None
    try:
        payload = json.loads(data)
        return payload["choices"][0]["delta"].get("content")
    except (json.JSONDecodeError, KeyError, IndexError):
        return None


class LLMClient:
    def __init__(
        self,
        api_key: str,
        model_id: str,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout: float | httpx.Timeout = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.model_id = model_id
        self.base_url = base_url
        self.timeout = timeout
        self.transport = transport
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            timeout=self.timeout,
            transport=self.transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def generate(self, messages: list[dict[str, str]]) -> str:
        response = await self._client.post(
            "/chat/completions",
            json={
                "model": self.model_id,
                "stream": False,
                "messages": [
                    {"role": msg["role"], "content": msg["content"]}
                    for msg in messages
                ],
            },
        )
        response.raise_for_status()
        payload = response.json()
        return payload["choices"][0]["message"]["content"]

    async def stream(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        async with self._client.stream(
            "POST",
            "/chat/completions",
            json={
                "model": self.model_id,
                "stream": True,
                "messages": [
                    {"role": msg["role"], "content": msg["content"]}
                    for msg in messages
                ],
            },
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                parse_result = parse_sse_line(line)
                if parse_result is not None:
                    yield parse_result
