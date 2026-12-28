import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from rath_cli.types import (
    ContentBlock,
    Message,
    MessageEndEvent,
    MessageStartEvent,
    ProviderErrorEvent,
    StreamEvent,
    TextBlock,
    TextDeltaEvent,
    ToolCallBlock,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    ToolResultBlock,
    Usage,
    UsageEvent,
)


@dataclass(frozen=True, slots=True)
class MalformedToolCall:
    """Recorded when a streamed tool call's JSON arguments cannot be parsed as a dict."""

    id: str
    name: str
    raw_arguments: str
    error: str

    def to_tool_result(self) -> ToolResultBlock:
        """Convert into an error ToolResultBlock so the model can self-correct."""
        return ToolResultBlock(
            tool_call_id=self.id,
            content=f"Invalid tool call arguments for '{self.name}': {self.error}",
            is_error=True,
        )


@dataclass(frozen=True, slots=True)
class AccumulatedResponse:
    """Complete result assembled from one streamed assistant turn."""

    message: Message
    finish_reason: str | None = None
    usage: Usage | None = None
    message_id: str | None = None
    model: str | None = None
    malformed_tool_calls: tuple[MalformedToolCall, ...] = ()
    error: ProviderErrorEvent | None = None

    @property
    def tool_calls(self) -> list[ToolCallBlock]:
        return [b for b in self.message.content if isinstance(b, ToolCallBlock)]


@dataclass(slots=True)
class _PendingToolCall:
    id: str
    name: str
    chunks: list[str] = field(default_factory=list)


def _merge_usage(current: Usage | None, incoming: Usage | None) -> Usage | None:
    if incoming is None:
        return current
    if current is None:
        return incoming
    prompt = (
        incoming.prompt_tokens
        if incoming.prompt_tokens is not None
        else current.prompt_tokens
    )
    completion = (
        incoming.completion_tokens
        if incoming.completion_tokens is not None
        else current.completion_tokens
    )
    total = incoming.total_tokens
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    if total is None:
        total = current.total_tokens
    return Usage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        cached_tokens=incoming.cached_tokens
        if incoming.cached_tokens is not None
        else current.cached_tokens,
        reasoning_tokens=incoming.reasoning_tokens
        if incoming.reasoning_tokens is not None
        else current.reasoning_tokens,
    )


class StreamAccumulator:
    """Pure state machine that assembles StreamEvents into an AccumulatedResponse."""

    def __init__(self) -> None:
        self._message_id: str | None = None
        self._model: str | None = None
        self._finish_reason: str | None = None
        self._usage: Usage | None = None
        self._error: ProviderErrorEvent | None = None

        self._blocks: list[ContentBlock] = []
        self._text_parts: list[str] = []
        self._pending: dict[str, _PendingToolCall] = {}  # call_id -> in-flight buffer
        self._malformed: list[MalformedToolCall] = []

    def _flush_text(self) -> None:
        if self._text_parts:
            text = "".join(self._text_parts)
            self._text_parts.clear()
            if text:
                self._blocks.append(TextBlock(text=text))

    def _finalize_tool_call(self, call_id: str) -> None:
        pending = self._pending.pop(call_id, None)
        if pending is None:
            return

        raw = "".join(pending.chunks)
        if not raw.strip():
            # Zero-argument tools sometimes stream "" instead of "{}"
            self._blocks.append(
                ToolCallBlock(id=pending.id, name=pending.name, arguments={})
            )
            return

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            self._malformed.append(
                MalformedToolCall(
                    id=pending.id,
                    name=pending.name,
                    raw_arguments=raw,
                    error=f"Invalid JSON: {exc}",
                )
            )
            return

        if not isinstance(parsed, dict):
            self._malformed.append(
                MalformedToolCall(
                    id=pending.id,
                    name=pending.name,
                    raw_arguments=raw,
                    error=f"Expected JSON object for tool arguments, got {type(parsed).__name__}",
                )
            )
            return

        self._blocks.append(
            ToolCallBlock(id=pending.id, name=pending.name, arguments=parsed)
        )

    def feed(self, event: StreamEvent) -> None:
        match event:
            case MessageStartEvent(message_id=mid, model=model):
                self._message_id = mid
                self._model = model

            case TextDeltaEvent(text=text):
                if text:
                    self._text_parts.append(text)

            case ToolCallStartEvent(id=call_id, name=name):
                self._flush_text()
                self._pending[call_id] = _PendingToolCall(id=call_id, name=name)

            case ToolCallDeltaEvent(id=call_id, arguments_delta=delta):
                pending = self._pending.get(call_id)
                if pending is not None:
                    pending.chunks.append(delta)

            case ToolCallEndEvent(id=call_id):
                self._flush_text()
                self._finalize_tool_call(call_id)

            case UsageEvent(usage=usage):
                self._usage = _merge_usage(self._usage, usage)

            case MessageEndEvent(finish_reason=reason, usage=usage):
                self._finish_reason = reason
                self._usage = _merge_usage(self._usage, usage)

            case ProviderErrorEvent():
                self._error = event

    def build(self) -> AccumulatedResponse:
        """Finalize any remaining buffered text or unclosed tool calls and return the result."""
        self._flush_text()
        # Defensive: if a stream ended without ToolCallEndEvent for a started call,
        # record it as malformed (or finalize if complete) instead of silently dropping it.
        for call_id in list(self._pending.keys()):
            pending = self._pending.pop(call_id)
            self._malformed.append(
                MalformedToolCall(
                    id=pending.id,
                    name=pending.name,
                    raw_arguments="".join(pending.chunks),
                    error="Tool call stream ended before ToolCallEndEvent.",
                )
            )

        return AccumulatedResponse(
            message=Message.assistant(content=list(self._blocks)),
            finish_reason=self._finish_reason,
            usage=self._usage,
            message_id=self._message_id,
            model=self._model,
            malformed_tool_calls=tuple(self._malformed),
            error=self._error,
        )


async def accumulate_stream(
    events: AsyncIterator[StreamEvent],
) -> AccumulatedResponse:
    """Convenience helper to consume an entire StreamEvent iterator into an AccumulatedResponse."""
    acc = StreamAccumulator()
    try:
        async for event in events:
            acc.feed(event)
    finally:
        aclose = getattr(events, "aclose", None)
        if callable(aclose):
            await aclose()
    return acc.build()
