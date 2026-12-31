import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from types import TracebackType
from typing import Any, Self

import httpx

from rath_cli.provider.base import (
    AuthenticationError,
    ContextLengthError,
    InvalidRequestError,
    ProviderConnectionError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
)
from rath_cli.provider.catalog import (
    extract_context_window_from_models_payload,
    extract_model_ids,
    fetch_models_dev_context_window,
)
from rath_cli.sse import iter_sse_events
from rath_cli.types import (
    Message,
    MessageEndEvent,
    MessageStartEvent,
    ModelMetadata,
    ModelRequest,
    ProviderErrorEvent,
    StreamEvent,
    TextBlock,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    ToolResultBlock,
    ToolSpec,
    Usage,
    UsageEvent,
)


def message_to_openai(msg: Message) -> list[dict[str, object]]:

    match msg.role:
        case "system" | "user":
            if any(not isinstance(b, TextBlock) for b in msg.content):
                raise InvalidRequestError(f"{msg.role} message may only contain text")
            return [{"role": msg.role, "content": msg.text}]

        case "assistant":
            out: dict[str, object] = {"role": "assistant", "content": msg.text or None}
            calls = [b for b in msg.content if isinstance(b, ToolCallBlock)]
            if calls:
                out["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {
                            "name": c.name,
                            "arguments": json.dumps(c.arguments),  # ← must be a STRING
                        },
                    }
                    for c in calls
                ]
            return [out]

        case "tool":
            return [
                {
                    "role": "tool",
                    "tool_call_id": b.tool_call_id,
                    # OpenAI has no is_error field, so this translation loses information.
                    # Prefixing the text is a common workaround.
                    "content": f"Error: {b.content}" if b.is_error else b.content,
                }
                for b in msg.content
                if isinstance(b, ToolResultBlock)
            ]


def _tool_to_openai(tool: ToolSpec) -> dict[str, object]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema,
        },
    }


def _build_body(
    request: ModelRequest, *, include_usage: bool = True
) -> dict[str, object]:
    messages: list[dict[str, object]] = []
    if request.system is not None:
        messages.append({"role": "system", "content": request.system})
    for msg in request.messages:
        messages.extend(message_to_openai(msg))

    body: dict[str, object] = {
        "model": request.model,
        "messages": messages,
        "stream": True,
    }

    if request.tools:
        body["tools"] = [_tool_to_openai(t) for t in request.tools]
    if request.temperature is not None:
        body["temperature"] = request.temperature
    if request.max_tokens is not None:
        body["max_tokens"] = request.max_tokens
    if include_usage:
        body["stream_options"] = {
            "include_usage": True
        }  # otherwise OpenAI never streams usage
    return body


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _error_from_response(
    status: int, headers: httpx.Headers, body_text: str, provider: str
) -> ProviderError:
    # 1. Try to pull a readable message out of {"error": {"message": ..., "code": ...}}
    message, code = body_text[:500], None
    try:
        err = json.loads(body_text).get("error", {})
        if isinstance(err, dict):
            message = err.get("message") or message
            code = err.get("code") or err.get("type")
        elif isinstance(err, str):
            message = err
    except ValueError, AttributeError:
        pass  # body was not JSON (e.g. an HTML 502 page)

    # 2. Pick the exception class
    if status in (401, 403):
        return AuthenticationError(message, provider=provider, status_code=status)
    if status == 429:
        delay = _parse_retry_after(headers.get("retry-after"))
        if code in ("FreeUsageLimitError", "insufficient_quota"):
            if delay:
                message = f"{message} Provider retry delay: {delay:g} seconds."
            return RateLimitError(
                message,
                retryable=False,
                retry_after=delay,
                provider=provider,
                status_code=status,
            )
        return RateLimitError(
            message, retry_after=delay, provider=provider, status_code=status
        )
    if status in (400, 413, 422):
        text = f"{code} {message}".lower()
        if (
            "context_length" in text
            or "maximum context" in text
            or "too many tokens" in text
            or "exceeds the available context size" in text
            or "exceed_context_size" in text
            or "context window" in text
        ):
            return ContextLengthError(message, provider=provider, status_code=status)
        return InvalidRequestError(message, provider=provider, status_code=status)
    if status >= 500:
        return ProviderUnavailableError(message, provider=provider, status_code=status)
    return ProviderError(message, provider=provider, status_code=status)


_FINISH_REASONS = {
    "stop": "stop",
    "length": "length",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "content_filter": "content_filter",
}


class _StreamNormalizer:
    """Turn decoded OpenAI chunk dicts into StreamEvents. No I/O."""

    def __init__(self) -> None:
        self.started = False
        self.open_tool_calls: dict[int, str] = {}
        self.finish_reason: str | None = None
        self.usage: Usage | None = None
        self.done = False

    def feed(self, payload: dict) -> list[StreamEvent]:
        events: list[StreamEvent] = []

        if "error" in payload:
            err = payload["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            code = err.get("code") or err.get("type") if isinstance(err, dict) else None
            events.append(
                ProviderErrorEvent(message=msg, code=str(code) if code else None)
            )
            self.done = True
            return events

        if not self.started:
            self.started = True
            events.append(
                MessageStartEvent(
                    message_id=payload.get("id"), model=payload.get("model")
                )
            )

        if isinstance(payload.get("usage"), dict):
            self.usage = Usage.model_validate(payload["usage"])
            events.append(UsageEvent(usage=self.usage))

        choices = payload.get("choices") or []
        if not choices:
            return events
        choice = choices[0]
        delta = choice.get("delta") or {}

        content = delta.get("content")
        if isinstance(content, str) and content:
            events.append(TextDeltaEvent(text=content))

        for tc in delta.get("tool_calls") or []:
            idx = tc.get("index", 0)
            fn = tc.get("function") or {}

            if idx not in self.open_tool_calls:
                call_id = tc.get("id") or f"call_{idx}"
                name = fn.get("name") or ""
                self.open_tool_calls[idx] = call_id
                events.append(ToolCallStartEvent(id=call_id, name=name))

            args = fn.get("arguments")
            if isinstance(args, str) and args:
                events.append(
                    ToolCallDeltaEvent(
                        id=self.open_tool_calls[idx], arguments_delta=args
                    )
                )

        raw_reason = choice.get("finish_reason")
        if raw_reason is not None and self.finish_reason is None:
            self.finish_reason = _FINISH_REASONS.get(raw_reason, raw_reason)
            for call_id in self.open_tool_calls.values():
                events.append(ToolCallEndEvent(id=call_id))
            self.open_tool_calls.clear()

        return events

    def finish(self) -> list[StreamEvent]:
        if self.done:
            return []
        if self.finish_reason is None:
            raise ProviderError("Stream ended unexpectedly", retryable=True)
        self.done = True
        return [MessageEndEvent(finish_reason=self.finish_reason, usage=self.usage)]


class OpenAICompatibleProvider:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.openai.com/v1",
        provider_name: str = "openai",
        timeout: float | httpx.Timeout = 60.0,
        extra_headers: dict[str, str] | None = None,
        include_usage: bool = True,
        free_model_shaping: bool = False,
        auto_free_lane: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._name = provider_name
        self._include_usage = include_usage
        self._free_model_shaping = free_model_shaping
        self._auto_free_lane = auto_free_lane
        self._detected_context_windows: dict[str, int] = {}
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={
                **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
                **(extra_headers or {}),
            },
            timeout=timeout,
            transport=transport,
        )

    @property
    def name(self) -> str:
        return self._name

    def metadata(self, model: str) -> ModelMetadata:
        return ModelMetadata(
            model=model,
            provider=self.name,
            context_window=self._detected_context_windows.get(model),
        )

    async def list_models(self) -> tuple[str, ...]:
        """List models using the same endpoint and credentials as inference."""
        base_url = self._client.base_url
        path = "/models"
        if str(base_url).rstrip("/") == "https://opencode.ai/inference/openai/v1":
            path = "https://opencode.ai/inference/v1/models"
        response = await self._client.get(path)
        response.raise_for_status()
        models = extract_model_ids(response.json())
        if self._free_model_shaping:
            return tuple(model for model in models if _is_free_model_id(model))
        if base_url.host == "api.openai.com":
            return tuple(
                model
                for model in models
                if not model.startswith(
                    (
                        "text-embedding-",
                        "text-moderation-",
                        "omni-moderation-",
                        "gpt-image-",
                        "chatgpt-image-",
                        "dall-e-",
                        "whisper-",
                        "tts-",
                        "sora-",
                    )
                )
                and not any(
                    part in model for part in ("-realtime", "-transcribe", "-tts")
                )
            )
        return models

    async def probe_context_window(
        self, model: str, *, timeout: float = 5.0
    ) -> int | None:
        """Discover ``model``'s context window from live ``/models`` or cached models.dev."""
        cached = self._detected_context_windows.get(model)
        if cached is not None:
            return cached

        try:
            response = await self._client.get("/models", timeout=timeout)
            if response.status_code == 200:
                ctx = extract_context_window_from_models_payload(
                    response.json(), model=model
                )
                if ctx is not None:
                    self._detected_context_windows[model] = ctx
                    return ctx
        except (httpx.HTTPError, ValueError):
            pass

        ctx = await fetch_models_dev_context_window(
            self.name, model, timeout=timeout
        )
        if ctx is not None:
            self._detected_context_windows[model] = ctx
        return ctx

    async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        body = _build_body(request, include_usage=self._include_usage)
        zen_calls = None
        if self._free_model_shaping or (
            self._auto_free_lane and _is_free_model_id(request.model)
        ):
            from rath_cli.provider.zen.calls import ZenCalls
            from rath_cli.provider.zen.shape import shape_chat_body

            body, tool_names = shape_chat_body(body)
            zen_calls = ZenCalls(tool_names)
        normalizer = _StreamNormalizer()

        try:
            async with self._client.stream(
                "POST", "/chat/completions", json=body
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise _error_from_response(
                        response.status_code,
                        response.headers,
                        response.text,
                        self.name,
                    )

                async with aclosing(iter_sse_events(response.aiter_text())) as sse:
                    async for event in sse:
                        data = event.data.strip()
                        if data == "[DONE]":
                            break
                        try:
                            payload = json.loads(data)
                        except json.JSONDecodeError as exc:
                            raise ProviderError(
                                f"Malformed stream JSON: {exc}", provider=self.name
                            ) from exc
                        if not isinstance(payload, dict):
                            raise ProviderError(
                                "Malformed stream JSON: expected object",
                                provider=self.name,
                            )

                        for ev in normalizer.feed(payload):
                            if zen_calls is None:
                                yield ev
                            else:
                                for item in zen_calls.adapt(ev):
                                    yield item
                        if normalizer.done:
                            return

            for ev in normalizer.finish():
                yield ev

        except ProviderError as exc:
            if exc.provider is None:
                exc.provider = self.name
            raise
        except httpx.TimeoutException as exc:
            raise ProviderConnectionError(
                f"Timed out: {exc}", provider=self.name
            ) from exc
        except httpx.RequestError as exc:
            raise ProviderConnectionError(
                f"Connection failed: {exc}", provider=self.name
            ) from exc

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()


_FREE_MODEL_IDS = frozenset({"big-pickle"})


def _is_free_model_id(model: str) -> bool:
    """True for Zen free-tier chat models (``*-free`` and stealth ``big-pickle``)."""
    return model in _FREE_MODEL_IDS or model.lower().endswith("-free")


def openrouter_provider(
    api_key: str,
    *,
    app_name: str | None = None,
    app_url: str | None = None,
    **kwargs: Any,
) -> OpenAICompatibleProvider:
    headers: dict[str, str] = {}
    if app_url:
        headers["HTTP-Referer"] = app_url
    if app_name:
        headers["X-Title"] = app_name
    return OpenAICompatibleProvider(
        api_key,
        base_url="https://openrouter.ai/api/v1",
        provider_name="openrouter",
        extra_headers=headers,
        **kwargs,
    )
