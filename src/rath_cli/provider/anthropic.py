import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from types import TracebackType
from typing import Self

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
from rath_cli.provider.catalog import extract_model_ids, fetch_models_dev_context_window
from rath_cli.sse import iter_sse_events
from rath_cli.types import (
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

DEFAULT_ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 16384

_STOP_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_use",
    "refusal": "content_filter",
}


def _block_to_anthropic_user(block: TextBlock | ToolResultBlock) -> dict[str, object]:
    if isinstance(block, TextBlock):
        return {"type": "text", "text": block.text}
    return {
        "type": "tool_result",
        "tool_use_id": block.tool_call_id,
        "content": block.content,
        "is_error": block.is_error,
    }


def _tool_to_anthropic(tool: ToolSpec) -> dict[str, object]:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
    }


def _build_body(
    request: ModelRequest,
    *,
    default_max_tokens: int = DEFAULT_MAX_TOKENS,
) -> dict[str, object]:
    system_parts: list[str] = []
    if request.system is not None:
        system_parts.append(request.system)

    messages: list[dict[str, object]] = []

    for msg in request.messages:
        match msg.role:
            case "system":
                if any(not isinstance(b, TextBlock) for b in msg.content):
                    raise InvalidRequestError("system message may only contain text")
                system_parts.append(msg.text)

            case "user":
                blocks: list[dict[str, object]] = []
                for block in msg.content:
                    if not isinstance(block, (TextBlock, ToolResultBlock)):
                        raise InvalidRequestError(
                            "user message may only contain text or tool results"
                        )
                    blocks.append(_block_to_anthropic_user(block))
                _append_or_merge(messages, "user", blocks)

            case "tool":
                blocks = []
                for block in msg.content:
                    if not isinstance(block, ToolResultBlock):
                        raise InvalidRequestError(
                            "tool message may only contain tool results"
                        )
                    blocks.append(_block_to_anthropic_user(block))
                if blocks:
                    _append_or_merge(messages, "user", blocks)

            case "assistant":
                assistant_blocks: list[dict[str, object]] = []
                for block in msg.content:
                    if isinstance(block, TextBlock):
                        if block.text:
                            assistant_blocks.append(
                                {"type": "text", "text": block.text}
                            )
                    elif isinstance(block, ToolCallBlock):
                        assistant_blocks.append(
                            {
                                "type": "tool_use",
                                "id": block.id,
                                "name": block.name,
                                "input": block.arguments,
                            }
                        )
                    else:
                        raise InvalidRequestError(
                            "assistant message may only contain text or tool calls"
                        )
                _append_or_merge(messages, "assistant", assistant_blocks)

    body: dict[str, object] = {
        "model": request.model,
        "messages": messages,
        "max_tokens": (
            request.max_tokens if request.max_tokens is not None else default_max_tokens
        ),
        "stream": True,
    }
    if request.tools:
        body["tools"] = [_tool_to_anthropic(t) for t in request.tools]
    if system_parts:
        body["system"] = "\n\n".join(system_parts)
    if request.temperature is not None:
        body["temperature"] = request.temperature
    return body


def _append_or_merge(
    messages: list[dict[str, object]],
    role: str,
    blocks: list[dict[str, object]],
) -> None:
    """Append a message, merging consecutive same-role messages per Anthropic rules."""
    if messages and messages[-1]["role"] == role:
        existing = messages[-1]["content"]
        if isinstance(existing, list):
            existing.extend(blocks)
            return
    messages.append({"role": role, "content": blocks})


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _error_from_response(
    status: int,
    headers: httpx.Headers,
    body_text: str,
    provider: str,
) -> ProviderError:
    message, err_type = body_text[:500], None
    try:
        parsed = json.loads(body_text)
        err = parsed.get("error", {}) if isinstance(parsed, dict) else {}
        if isinstance(err, dict):
            message = err.get("message") or message
            err_type = err.get("type")
        elif isinstance(err, str):
            message = err
    except ValueError, AttributeError:
        pass

    if status in (401, 403):
        return AuthenticationError(message, provider=provider, status_code=status)
    if status == 429:
        return RateLimitError(
            message,
            retry_after=_parse_retry_after(headers.get("retry-after")),
            provider=provider,
            status_code=status,
        )
    if status in (400, 413, 422):
        text = f"{err_type} {message}".lower()
        if (
            "prompt is too long" in text
            or "context_length" in text
            or "maximum context" in text
            or "too many tokens" in text
        ):
            return ContextLengthError(message, provider=provider, status_code=status)
        return InvalidRequestError(message, provider=provider, status_code=status)
    if status >= 500:
        return ProviderUnavailableError(message, provider=provider, status_code=status)
    return ProviderError(message, provider=provider, status_code=status)


class _AnthropicStreamNormalizer:
    """Turn decoded Anthropic SSE events into normalized StreamEvents. No I/O."""

    def __init__(self) -> None:
        self.started = False
        self.open_tool_calls: dict[int, str] = {}
        self.finish_reason: str | None = None
        self.cached_tokens: int | None = None
        self.cache_write_tokens = 0
        self.input_tokens: int | None = None
        self.output_tokens: int | None = None
        self.done = False

    def _current_usage(self) -> Usage | None:
        if self.input_tokens is None and self.output_tokens is None:
            return None
        # Anthropic reports cache reads and writes outside input_tokens.
        prompt = (
            self.input_tokens + (self.cached_tokens or 0) + self.cache_write_tokens
            if self.input_tokens is not None
            else None
        )
        total = (
            prompt + self.output_tokens
            if prompt is not None and self.output_tokens is not None
            else None
        )
        return Usage(
            prompt_tokens=prompt,
            cached_tokens=self.cached_tokens,
            completion_tokens=self.output_tokens,
            total_tokens=total,
        )

    def feed(
        self,
        event_type: str | None,
        payload: dict[str, object],
    ) -> list[StreamEvent]:
        ev_type = event_type or (
            payload.get("type") if isinstance(payload.get("type"), str) else None
        )
        events: list[StreamEvent] = []

        if ev_type == "ping":
            return events

        if ev_type == "error":
            err = payload.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err)
                code = err.get("type")
            else:
                msg = str(err or payload)
                code = None
            events.append(
                ProviderErrorEvent(
                    message=msg,
                    code=str(code) if code is not None else None,
                )
            )
            self.done = True
            return events

        if ev_type == "message_start":
            msg_obj = payload.get("message")
            if isinstance(msg_obj, dict):
                self.started = True
                events.append(
                    MessageStartEvent(
                        message_id=(
                            msg_obj["id"]
                            if isinstance(msg_obj.get("id"), str)
                            else None
                        ),
                        model=(
                            msg_obj["model"]
                            if isinstance(msg_obj.get("model"), str)
                            else None
                        ),
                    )
                )
                usage_obj = msg_obj.get("usage")
                if isinstance(usage_obj, dict):
                    self.cached_tokens = usage_obj.get("cache_read_input_tokens")
                    self.cache_write_tokens = (
                        usage_obj.get("cache_creation_input_tokens") or 0
                    )
                    if isinstance(usage_obj.get("input_tokens"), int):
                        self.input_tokens = usage_obj["input_tokens"]
                    if isinstance(usage_obj.get("output_tokens"), int):
                        self.output_tokens = usage_obj["output_tokens"]
                    usage = self._current_usage()
                    if usage is not None:
                        events.append(UsageEvent(usage=usage))
            return events

        if ev_type == "content_block_start":
            idx = payload.get("index", 0)
            block = payload.get("content_block")
            if (
                isinstance(idx, int)
                and isinstance(block, dict)
                and block.get("type") == "tool_use"
            ):
                call_id = (
                    block["id"] if isinstance(block.get("id"), str) else f"call_{idx}"
                )
                name = block["name"] if isinstance(block.get("name"), str) else ""
                self.open_tool_calls[idx] = call_id
                events.append(ToolCallStartEvent(id=call_id, name=name))
            return events

        if ev_type == "content_block_delta":
            idx = payload.get("index", 0)
            delta = payload.get("delta")
            if not isinstance(delta, dict):
                return events
            delta_type = delta.get("type")
            if delta_type == "text_delta":
                text = delta.get("text")
                if isinstance(text, str) and text:
                    events.append(TextDeltaEvent(text=text))
            elif delta_type == "input_json_delta":
                partial = delta.get("partial_json")
                if (
                    isinstance(idx, int)
                    and idx in self.open_tool_calls
                    and isinstance(partial, str)
                    and partial
                ):
                    events.append(
                        ToolCallDeltaEvent(
                            id=self.open_tool_calls[idx],
                            arguments_delta=partial,
                        )
                    )
            return events

        if ev_type == "content_block_stop":
            idx = payload.get("index", 0)
            if isinstance(idx, int) and idx in self.open_tool_calls:
                call_id = self.open_tool_calls.pop(idx)
                events.append(ToolCallEndEvent(id=call_id))
            return events

        if ev_type == "message_delta":
            delta = payload.get("delta")
            if isinstance(delta, dict):
                raw_reason = delta.get("stop_reason")
                if isinstance(raw_reason, str):
                    self.finish_reason = _STOP_REASONS.get(raw_reason, raw_reason)
            usage_obj = payload.get("usage")
            if isinstance(usage_obj, dict):
                if isinstance(usage_obj.get("input_tokens"), int):
                    self.input_tokens = usage_obj["input_tokens"]
                if isinstance(usage_obj.get("output_tokens"), int):
                    self.output_tokens = usage_obj["output_tokens"]
                usage = self._current_usage()
                if usage is not None:
                    events.append(UsageEvent(usage=usage))
            return events

        if ev_type == "message_stop":
            for call_id in self.open_tool_calls.values():
                events.append(ToolCallEndEvent(id=call_id))
            self.open_tool_calls.clear()
            self.done = True
            events.append(
                MessageEndEvent(
                    finish_reason=self.finish_reason or "stop",
                    usage=self._current_usage(),
                )
            )
            return events

        return events

    def finish(self) -> list[StreamEvent]:
        if self.done:
            return []
        raise ProviderError("Stream ended unexpectedly", retryable=True)


class AnthropicProvider:
    """Provider adapter for the Anthropic Messages API."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.anthropic.com",
        anthropic_version: str = DEFAULT_ANTHROPIC_VERSION,
        default_max_tokens: int = DEFAULT_MAX_TOKENS,
        timeout: float | httpx.Timeout = 60.0,
        extra_headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._default_max_tokens = default_max_tokens
        self._detected_context_windows: dict[str, int] = {}
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={
                "x-api-key": api_key,
                "anthropic-version": anthropic_version,
                "content-type": "application/json",
                **(extra_headers or {}),
            },
            timeout=timeout,
            transport=transport,
        )

    @property
    def name(self) -> str:
        return "anthropic"

    def metadata(self, model: str) -> ModelMetadata:
        return ModelMetadata(
            model=model,
            provider=self.name,
            context_window=self._detected_context_windows.get(model),
        )

    async def list_models(self) -> tuple[str, ...]:
        response = await self._client.get("/v1/models", params={"limit": 1000})
        response.raise_for_status()
        return extract_model_ids(response.json())

    async def probe_context_window(
        self, model: str, *, timeout: float = 5.0
    ) -> int | None:
        """Discover ``model``'s context window from cached models.dev."""
        cached = self._detected_context_windows.get(model)
        if cached is not None:
            return cached
        ctx = await fetch_models_dev_context_window(
            self.name, model, timeout=timeout
        )
        if ctx is not None:
            self._detected_context_windows[model] = ctx
        return ctx

    async def stream(self, request: ModelRequest) -> AsyncGenerator[StreamEvent]:
        body = _build_body(request, default_max_tokens=self._default_max_tokens)
        normalizer = _AnthropicStreamNormalizer()

        try:
            async with self._client.stream("POST", "/v1/messages", json=body) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise _error_from_response(
                        resp.status_code,
                        resp.headers,
                        resp.text,
                        self.name,
                    )

                async with aclosing(iter_sse_events(resp.aiter_text())) as sse:
                    async for event in sse:
                        data = event.data.strip()
                        if not data:
                            continue
                        try:
                            payload = json.loads(data)
                        except json.JSONDecodeError as exc:
                            raise ProviderError(
                                f"Malformed stream JSON: {exc}",
                                provider=self.name,
                            ) from exc
                        if not isinstance(payload, dict):
                            raise ProviderError(
                                "Malformed stream JSON: expected object",
                                provider=self.name,
                            )

                        for ev in normalizer.feed(event.event, payload):
                            yield ev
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
