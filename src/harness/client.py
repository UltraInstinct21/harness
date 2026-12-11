import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from types import TracebackType
from typing import Self

import httpx

from harness.sse import iter_sse_events


class StreamError(Exception):
    """Raised when an LLM response stream fails or terminates unexpectedly."""


def parse_stream_payload(data: str) -> tuple[str | None, bool]:
    """Parse one OpenAI/OpenRouter-style SSE JSON payload.

    Returns ``(content_delta, finished)`` where:
    - ``content_delta`` is a non-empty text chunk, or ``None`` if this event has
      no text (e.g., empty delta or usage-only chunk).
    - ``finished`` is ``True`` if the provider signaled a ``finish_reason``.

    Raises ``StreamError`` on malformed JSON or mid-stream API errors.
    """
    try:
        payload = json.loads(data)
    except json.JSONDecodeError as exc:
        raise StreamError(f"Malformed JSON in stream payload: {exc}") from exc

    if not isinstance(payload, dict):
        raise StreamError("Expected JSON object in stream payload.")

    if "error" in payload:
        error = payload["error"]
        if isinstance(error, dict):
            message = error.get("message") or str(error)
        else:
            message = str(error)
        raise StreamError(f"Mid-stream API error: {message}")

    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        # Usage-only or metadata-only chunk (e.g. {"choices": [], "usage": {...}}).
        return None, False

    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        return None, False

    finished = first_choice.get("finish_reason") is not None
    delta = first_choice.get("delta")
    if not isinstance(delta, dict):
        return None, finished

    content = delta.get("content")
    if isinstance(content, str) and content != "":
        return content, finished

    return None, finished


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
        """Stream assistant text chunks incrementally from the provider.

        Callers that may stop iterating early (e.g. ``break``) should wrap this
        generator in ``contextlib.aclosing(...)`` so the underlying HTTP stream
        is closed deterministically.

        Note: Cancelling a task or closing the stream closes the local HTTP
        connection, but does not necessarily guarantee immediate cancellation
        of inference on the provider's servers.
        """
        completed = False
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
            text_chunks = response.aiter_text()
            async with aclosing(iter_sse_events(text_chunks)) as events:
                try:
                    async for event in events:
                        if event.data.strip() == "[DONE]":
                            completed = True
                            break

                        content, finished = parse_stream_payload(event.data)
                        if finished:
                            completed = True
                        if content is not None:
                            yield content
                finally:
                    aclose = getattr(text_chunks, "aclose", None)
                    if aclose is not None:
                        await aclose()

        if not completed:
            raise StreamError("Stream ended unexpectedly before completion.")
