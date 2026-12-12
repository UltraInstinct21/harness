from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

Role = Literal["system", "user", "assistant", "tool"]


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class TextBlock(FrozenModel):
    type: Literal["text"] = "text"
    text: str


class ToolCallBlock(FrozenModel):
    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, object]


class ToolResultBlock(FrozenModel):
    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    content: str
    is_error: bool = False


ContentBlock = Annotated[
    TextBlock | ToolCallBlock | ToolResultBlock,
    Field(discriminator="type"),
]


class Message(FrozenModel):
    role: Role
    content: list[ContentBlock]

    @property
    def text(self) -> str:
        """Concatenated text of every ``TextBlock`` in the message."""
        return "".join(
            block.text for block in self.content if isinstance(block, TextBlock)
        )

    @classmethod
    def _from_text_or_blocks(
        cls,
        role: Role,
        text: str | Sequence[ContentBlock] | None,
        content: str | Sequence[ContentBlock] | None,
    ) -> Message:
        value = content if content is not None else text
        if value is None:
            blocks: list[ContentBlock] = [TextBlock(text="")]
        elif isinstance(value, str):
            blocks = [TextBlock(text=value)]
        else:
            blocks = list(value)
        return cls(role=role, content=blocks)

    @classmethod
    def user(
        cls,
        text: str | Sequence[ContentBlock] | None = None,
        *,
        content: str | Sequence[ContentBlock] | None = None,
    ) -> Message:
        return cls._from_text_or_blocks("user", text, content)

    @classmethod
    def assistant(
        cls,
        text: str | Sequence[ContentBlock] | None = None,
        *,
        content: str | Sequence[ContentBlock] | None = None,
    ) -> Message:
        return cls._from_text_or_blocks("assistant", text, content)

    @classmethod
    def system(
        cls,
        text: str | Sequence[ContentBlock] | None = None,
        *,
        content: str | Sequence[ContentBlock] | None = None,
    ) -> Message:
        return cls._from_text_or_blocks("system", text, content)

    @classmethod
    def tool_result(
        cls,
        tool_call_id: str | ToolResultBlock,
        content: str = "",
        *,
        is_error: bool = False,
    ) -> Message:
        if isinstance(tool_call_id, ToolResultBlock):
            block = tool_call_id
        else:
            block = ToolResultBlock(
                tool_call_id=tool_call_id, content=content, is_error=is_error
            )
        return cls(role="tool", content=[block])


class Usage(FrozenModel):
    model_config = ConfigDict(populate_by_name=True, frozen=True)

    prompt_tokens: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("prompt_tokens", "input_tokens"),
    )
    completion_tokens: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("completion_tokens", "output_tokens"),
    )
    total_tokens: int | None = Field(default=None, ge=0)

    @property
    def input_tokens(self) -> int | None:
        return self.prompt_tokens

    @property
    def output_tokens(self) -> int | None:
        return self.completion_tokens


class MessageStartEvent(FrozenModel):
    type: Literal["message_start"] = "message_start"
    message_id: str | None = None
    model: str | None = None


class TextDeltaEvent(FrozenModel):
    type: Literal["text_delta"] = "text_delta"
    text: str


class ToolCallStartEvent(FrozenModel):
    type: Literal["tool_call_start"] = "tool_call_start"
    id: str
    name: str


class ToolCallDeltaEvent(FrozenModel):
    type: Literal["tool_call_delta"] = "tool_call_delta"
    id: str
    arguments_delta: str


class ToolCallEndEvent(FrozenModel):
    type: Literal["tool_call_end"] = "tool_call_end"
    id: str


class UsageEvent(FrozenModel):
    type: Literal["usage"] = "usage"
    usage: Usage


class MessageEndEvent(FrozenModel):
    type: Literal["message_end"] = "message_end"
    finish_reason: str | None = None
    usage: Usage | None = None


class ProviderErrorEvent(FrozenModel):
    type: Literal["error"] = "error"
    message: str
    code: str | None = None


# Discriminated union of every stream event, keyed on ``type``.
StreamEvent = Annotated[
    MessageStartEvent
    | TextDeltaEvent
    | ToolCallStartEvent
    | ToolCallDeltaEvent
    | ToolCallEndEvent
    | UsageEvent
    | MessageEndEvent
    | ProviderErrorEvent,
    Field(discriminator="type"),
]


class ModelMetadata(FrozenModel):
    provider: str
    model: str
    supports_tools: bool = False
    supports_streaming: bool = True
    context_window: int | None = Field(default=None, gt=0)
    

class ToolSpec(FrozenModel):
    """Provider-independent, JSON-serializable declaration of a tool."""

    name: str = Field(min_length=1)
    description: str = ""
    input_schema: dict[str, object] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    
class ModelRequest(FrozenModel):
    model: str
    messages: list[Message]
    system: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, gt=0)
    tools: list[ToolSpec] = Field(default_factory=list)
    metadata: ModelMetadata | None = None
