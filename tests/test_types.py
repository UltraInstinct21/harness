import pytest
from pydantic import TypeAdapter, ValidationError

from harness.types import (
    ContentBlock,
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
    Usage,
    UsageEvent,
)

stream_event_adapter: TypeAdapter[StreamEvent] = TypeAdapter(StreamEvent)
content_block_adapter: TypeAdapter[ContentBlock] = TypeAdapter(ContentBlock)


def test_content_block_discriminated_union() -> None:
    text = content_block_adapter.validate_python({"type": "text", "text": "hello"})
    call = content_block_adapter.validate_python(
        {"type": "tool_call", "id": "call_1", "name": "add", "arguments": {"a": 1}}
    )
    result = content_block_adapter.validate_python(
        {"type": "tool_result", "tool_call_id": "call_1", "content": "2"}
    )

    assert text == TextBlock(text="hello")
    assert call == ToolCallBlock(id="call_1", name="add", arguments={"a": 1})
    assert result == ToolResultBlock(
        tool_call_id="call_1", content="2", is_error=False
    )


def test_content_block_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        content_block_adapter.validate_python({"type": "audio", "url": "x"})


def test_stream_event_discriminated_union() -> None:
    assert stream_event_adapter.validate_python(
        {"type": "message_start", "message_id": "msg_1", "model": "gpt-4o"}
    ) == MessageStartEvent(message_id="msg_1", model="gpt-4o")

    assert stream_event_adapter.validate_python(
        {"type": "text_delta", "text": "hi"}
    ) == TextDeltaEvent(text="hi")

    assert stream_event_adapter.validate_python(
        {"type": "tool_call_start", "id": "c1", "name": "read_file"}
    ) == ToolCallStartEvent(id="c1", name="read_file")

    assert stream_event_adapter.validate_python(
        {"type": "tool_call_delta", "id": "c1", "arguments_delta": '{"path":'}
    ) == ToolCallDeltaEvent(id="c1", arguments_delta='{"path":')

    assert stream_event_adapter.validate_python(
        {"type": "tool_call_end", "id": "c1"}
    ) == ToolCallEndEvent(id="c1")

    assert stream_event_adapter.validate_python(
        {"type": "usage", "usage": {"input_tokens": 10, "output_tokens": 5}}
    ) == UsageEvent(usage=Usage(prompt_tokens=10, completion_tokens=5))

    assert stream_event_adapter.validate_python(
        {"type": "message_end", "finish_reason": "stop"}
    ) == MessageEndEvent(finish_reason="stop")

    assert stream_event_adapter.validate_python(
        {"type": "error", "message": "rate limited", "code": "429"}
    ) == ProviderErrorEvent(message="rate limited", code="429")


def test_stream_event_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        stream_event_adapter.validate_python({"type": "unknown_event"})


def test_usage_accepts_openai_and_anthropic_aliases() -> None:
    openai_usage = Usage.model_validate(
        {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}
    )
    anthropic_usage = Usage.model_validate({"input_tokens": 12, "output_tokens": 8})

    assert openai_usage.input_tokens == 12
    assert openai_usage.output_tokens == 8
    assert openai_usage.total_tokens == 20

    assert anthropic_usage.prompt_tokens == 12
    assert anthropic_usage.completion_tokens == 8
    assert anthropic_usage.input_tokens == 12
    assert anthropic_usage.output_tokens == 8


def test_usage_rejects_negative_tokens() -> None:
    with pytest.raises(ValidationError):
        Usage(prompt_tokens=-1)


def test_message_helpers_and_text_property() -> None:
    user_msg = Message.user("Hello")
    system_msg = Message.system("Be concise.")
    tool_msg = Message.tool_result("call_1", "42", is_error=False)
    mixed_assistant = Message.assistant(
        [
            TextBlock(text="Let me check. "),
            ToolCallBlock(id="call_1", name="calc", arguments={"x": 1}),
            TextBlock(text="Done."),
        ]
    )

    assert user_msg.role == "user"
    assert user_msg.text == "Hello"
    assert system_msg.role == "system"
    assert system_msg.text == "Be concise."
    assert tool_msg.role == "tool"
    assert tool_msg.content == [
        ToolResultBlock(tool_call_id="call_1", content="42", is_error=False)
    ]
    assert mixed_assistant.text == "Let me check. Done."


def test_model_request_and_metadata_validation() -> None:
    meta = ModelMetadata(provider="openrouter", model="claude-3.5", context_window=200000)
    req = ModelRequest(
        model="claude-3.5",
        messages=[Message.user("Hi")],
        system="You are helpful.",
        temperature=0.7,
        max_tokens=1024,
        metadata=meta,
    )
    assert req.temperature == 0.7
    assert req.max_tokens == 1024

    with pytest.raises(ValidationError):
        ModelRequest(model="m", messages=[], temperature=2.5)

    with pytest.raises(ValidationError):
        ModelRequest(model="m", messages=[], max_tokens=0)

    with pytest.raises(ValidationError):
        ModelMetadata(provider="p", model="m", context_window=0)


def test_models_are_frozen() -> None:
    event = TextDeltaEvent(text="hello")
    with pytest.raises(ValidationError):
        event.text = "mutated"  # type: ignore[misc]
